#!/usr/bin/env python3
"""Score v2.1 gold-prefix turns on a loopback OpenAI endpoint. Never run generated tools."""

from __future__ import annotations

import argparse
import http.client
import importlib.metadata
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from urllib.parse import urlsplit

from eval_contract import Aggregate, SPLITS, load_scorer, select, source_files
from handoff import private_location, regular, require, sha, source_lock

MAX_RESPONSE = 2 * 1024 * 1024


def endpoint(value):
    u = urlsplit(value)
    require(u.scheme == "http" and u.hostname in {"localhost", "127.0.0.1", "::1"}
            and u.username is None and u.password is None and not u.query and not u.fragment
            and u.path.rstrip("/") in ("", "/v1") and u.port != 0,
            "Use a loopback HTTP endpoint ending in /v1 without credentials")
    return ("127.0.0.1" if u.hostname == "localhost" else u.hostname, u.port or 80)


def read_template(location):
    from jinja2.sandbox import ImmutableSandboxedEnvironment

    location = Path(location)
    root = location if location.is_dir() else location.parent
    config = root / "tokenizer_config.json"
    values = {}
    if regular(config):
        require(config.stat().st_size < 16 * 1024 * 1024, "Tokenizer config exceeds the size limit")
        values = json.loads(config.read_bytes())
    source = root / "chat_template.jinja" if location.is_dir() else location
    if source.suffix == ".jinja" and regular(source):
        require(source.stat().st_size < 1024 * 1024, "Template exceeds the size limit")
        template = source.read_text(encoding="utf-8")
    else:
        template = values.get("chat_template")
    require(isinstance(template, str) and "<|im_start|>" in template and "<|im_end|>" in template,
            "Provide a local Qwen2.5 tokenizer directory, tokenizer_config.json or chat_template.jinja")
    env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True,
                                       extensions=["jinja2.ext.loopcontrols"])
    env.filters["tojson"] = lambda obj, **kwargs: json.dumps(obj, ensure_ascii=False, **kwargs)
    compiled = env.from_string(template)
    special = {k: v.get("content") if isinstance(v, dict) else v for k, v in values.items() if k.endswith("_token")}
    special.setdefault("eos_token", "<|im_end|>")
    require(special["eos_token"] == "<|im_end|>", "The tokenizer has a different end-of-turn token")

    def render(messages):
        text = compiled.render(messages=messages, tools=None, documents=None, add_generation_prompt=True, **special)
        require(text.endswith("<|im_start|>assistant\n"), "The template did not emit the Qwen assistant generation prefix")
        return text

    return render, sha(template.encode())


class Renderer:
    def __init__(self, args):
        self.kind = args.transport
        if self.kind == "auto":
            self.kind = "text" if args.tokenizer else "chat"
        self.route = "/v1/chat/completions" if self.kind == "chat" else "/v1/completions"
        self.meta = {"transport": self.kind, "template": "server" if self.kind == "chat" else "local"}
        if self.kind == "chat":
            require(args.tokenizer is None, "Use text or tokens transport with --tokenizer")
            return
        require(args.tokenizer is not None, "Text and tokens transports require a local --tokenizer")
        self.render, self.meta["template_sha256"] = read_template(args.tokenizer)
        if self.kind == "tokens":
            from tokenizers import Tokenizer
            root = args.tokenizer if args.tokenizer.is_dir() else args.tokenizer.parent
            path = root / "tokenizer.json"
            require(regular(path), "Missing tokenizer.json for token-ID transport")
            self.tokenizer = Tokenizer.from_file(str(path))
            self.tokenizer.no_padding()
            self.tokenizer.no_truncation()
            self.meta["tokenizer_sha256"] = sha(path.read_bytes())

    def prompt(self, messages):
        if self.kind == "chat":
            return {"messages": messages}
        text = self.render(messages)
        if self.kind == "tokens":
            return {"prompt": self.tokenizer.encode(text, add_special_tokens=False).ids}
        return {"prompt": text}


class EndpointError(Exception):
    """Only local, non-sensitive error codes belong in the aggregate."""


class Client:
    def __init__(self, address, timeout):
        self.address = address
        self.timeout = timeout
        self.local = threading.local()
        self.connections = []
        self.lock = threading.Lock()

    def request(self, route, payload=None):
        conn = getattr(self.local, "conn", None)
        if conn is None:
            conn = http.client.HTTPConnection(*self.address, timeout=self.timeout)
            self.local.conn = conn
            with self.lock:
                self.connections.append(conn)
        body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            conn.request("GET" if body is None else "POST", route, body, {"Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                conn.close()
                raise EndpointError(f"http_{response.status}")
            data = response.read(MAX_RESPONSE + 1)
            if len(data) > MAX_RESPONSE:
                conn.close()
                raise EndpointError("oversized_response")
            return json.loads(data)
        except TimeoutError:
            conn.close()
            raise EndpointError("timeout") from None
        except (http.client.HTTPException, OSError):
            conn.close()
            raise EndpointError("connection_error") from None
        except (ValueError, TypeError):
            conn.close()
            raise EndpointError("invalid_response_json") from None

    def discover(self):
        data = self.request("/v1/models")
        require(isinstance(data, dict) and isinstance(data.get("data"), list), "Invalid /v1/models response")
        models = [item["id"] for item in data["data"] if isinstance(item, dict) and isinstance(item.get("id"), str)]
        if "nautical" in models:
            return "nautical"
        require(len(models) == 1, "Specify --model when multiple models or no models are listed")
        return models[0]

    def close(self):
        for conn in self.connections:
            conn.close()


def predict(case, renderer, client, model, scorer, budget):
    try:
        payload = {"model": model, "temperature": 0.0, "top_p": 1.0, "n": 1, "stream": False,
                   "max_tokens": budget, "stop": ["<|im_end|>"], **renderer.prompt(case.messages)}
    except Exception:
        return {"error": "template_error"}
    try:
        data = client.request(renderer.route, payload)
        choice = data["choices"][0]
        prediction = choice["message"]["content"] if renderer.kind == "chat" else choice["text"]
        if not isinstance(prediction, str):
            raise EndpointError("nontext_completion")
        usage = data.get("usage") or {}
        if not isinstance(usage, dict):
            usage = {}
    except EndpointError as exc:
        return {"error": str(exc)}
    except (KeyError, IndexError, TypeError, AttributeError):
        return {"error": "invalid_completion_envelope"}
    try:
        # Score the returned text verbatim. Do not repair JSON, trim reasoning,
        # dispatch a predicted tool, or insert a generated turn into a later prefix.
        scores = scorer.score(prediction, case.gold, case.allowed)
    except Exception:
        return {"error": "scorer_error"}
    return {"scores": scores, "length_limited": choice.get("finish_reason") == "length",
            "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens")}


def evaluate(cases, fn, jobs, max_errors, progress):
    aggregate = Aggregate()
    turns = iter(cases)
    pending = {}
    begin = time.monotonic()
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        while True:
            while len(pending) < jobs and sum(aggregate.errors.values()) < max_errors:
                case = next(turns, None)
                if case is None:
                    break
                pending[pool.submit(fn, case)] = case
            if not pending:
                break
            ready, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in ready:
                aggregate.add(pending.pop(future), future.result())
                if progress and aggregate.completed % progress == 0:
                    seconds = max(0.001, time.monotonic() - begin)
                    print(f"{aggregate.completed}/{len(cases)} turns, {aggregate.completed/seconds:.2f} turns/s, "
                          f"{sum(aggregate.errors.values())} request errors", file=sys.stderr, flush=True)
    elapsed = max(0.001, time.monotonic() - begin)
    report = aggregate.report()
    report["complete"] = aggregate.completed == len(cases) and not aggregate.errors
    report["not_attempted"] = len(cases) - aggregate.completed
    report["elapsed_seconds"] = round(elapsed, 3)
    report["scored_turns_per_second"] = round(report["all"]["n"] / elapsed, 3)
    return report


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--archive", type=Path, help="Original private Nautical-v2.1.zip")
    src.add_argument("--workspace", type=Path, help="The parent of an exact handoff-hydrated dataset directory")
    parser.add_argument("--endpoint", default="http://127.0.0.1:18787/v1")
    parser.add_argument("--model", help="Exact served alias, otherwise discovered through /v1/models")
    parser.add_argument("--label", default="local", help="Public-safe short label for the report")
    parser.add_argument("--tokenizer", type=Path, help="Trusted Qwen2.5 tokenizer directory or chat template")
    parser.add_argument("--transport", choices=("auto", "chat", "text", "tokens"), default="auto")
    parser.add_argument("--split", choices=SPLITS, default="validation")
    parser.add_argument("--permuted", "--reshuffle", action="store_true", help="Original menu-order perturbation")
    parser.add_argument("--limit", type=int, help="Maximum number of randomly selected assistant turns")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--category", action="append", default=[])
    parser.add_argument("--safety", action="append", default=[])
    parser.add_argument("--first-only", action="store_true")
    parser.add_argument("--jobs", "--concurrency", type=int, default=4)
    parser.add_argument("--max-tokens", type=int, default=384)
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--max-errors", type=int, default=8)
    parser.add_argument("--progress", type=int, default=25, help="Stderr progress every N requests, 0 disables it")
    parser.add_argument("--output", type=Path, help="New private summary JSON outside the repository")
    parser.add_argument("--plan", "--dry-run", action="store_true", help="Inspect selection and renderer without HTTP")
    return parser


def run(args):
    address = endpoint(args.endpoint)
    require(1 <= args.jobs <= 32 and 0 < args.timeout <= 1800, "Invalid request concurrency or timeout")
    require(1 <= args.max_tokens <= 384 and args.progress >= 0 and args.max_errors > 0, "Invalid generation limits")
    require(args.limit is None or args.limit >= 1, "Choose a positive turn limit")
    require(re.fullmatch(r"[A-Za-z0-9._-]{1,64}", args.label), "Use a plain experiment label")
    if args.output:
        path = private_location(args.output)
        require(path.parent.is_dir() and not path.exists(), "Choose a new report file in an existing private directory")
    renderer = Renderer(args)
    data = source_files(args)
    scorer = load_scorer(data)
    cases, selection = select(data["raw/revised.jsonl"], scorer, args)
    del data
    renderer.prompt(cases[0].messages)
    meta = {"label": args.label, "selection": selection, "source": source_lock()["archive"]["sha256"],
            "jsonschema": importlib.metadata.version("jsonschema"), "max_tokens": args.max_tokens,
            "greedy": True, "jobs": args.jobs, **renderer.meta}
    if args.plan:
        print(json.dumps({"plan": meta, "http_requests": 0}, indent=2))
        return 0
    client = Client(address, args.timeout)
    try:
        model = args.model or client.discover()
        meta["served_alias_sha256"] = sha(model.encode())
        report = evaluate(cases, lambda case: predict(case, renderer, client, model, scorer, args.max_tokens),
                          args.jobs, args.max_errors, args.progress)
    finally:
        client.close()
    report["run"] = meta
    encoded = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        with path.open("x", encoding="utf-8") as output:
            output.write(encoded + "\n")
        print(json.dumps({key: report[key] for key in ("all", "complete", "not_attempted", "errors",
                                                       "elapsed_seconds", "scored_turns_per_second", "run")}, indent=2))
    else:
        print(encoded)
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    os.umask(0o077)
    cli = arguments()
    try:
        sys.exit(run(cli.parse_args()))
    except (OSError, ValueError, KeyError, EndpointError, ImportError) as error:
        cli.error(str(error))
