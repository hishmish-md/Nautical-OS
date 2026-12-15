"""Keep PEFT adapter placement consistent with the locked runner's CPU merge.

Invoked only by launch.py in a separate, single-stage Python process.
"""
import runpy
import sys
from pathlib import Path

from handoff import require, source_lock, verify_workspace


def pin_adapter(model_class):
    original = model_class.from_pretrained.__func__

    def load_cpu(cls, model, *args, **kwargs):
        require(all(p.device.type == "cpu" for p in model.parameters()),
                "Expected the frozen base model entirely on CPU")
        kwargs["device_map"] = {"": "cpu"}
        return original(cls, model, *args, **kwargs)

    model_class.from_pretrained = classmethod(load_cpu)


def main():
    require(sys.argv[1:2] == ["merge"] and "--approved" in sys.argv,
            "Use launch.py for an approved merge only")
    here = Path.cwd().resolve()
    require(here.name == "dataset", "Expected the private training workspace")
    root = verify_workspace(here.parent, source_lock())
    script = root / "dataset" / "training" / "run.py"
    from peft import PeftModel

    pin_adapter(PeftModel)
    sys.path.insert(0, str(script.parent))
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()
