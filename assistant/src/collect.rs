//! Typed, read-only collectors for the local machine. Values reflect live observations.
use crate::{
    config::{Policy, Prefs, epoch, limit, sanitize},
    host::Host,
    protocol::{Arg, Args, Op, for_op},
};
use anyhow::{Context, Result, bail, ensure};
use serde_json::{Value, json};
use std::collections::HashMap;

pub fn inspect(
    host: &dyn Host,
    prefs: &Prefs,
    policy: &Policy,
    op: Op,
    args: &Args,
) -> Result<Value> {
    let spec = for_op(op);
    ensure!(
        spec.enabled(prefs, policy),
        "Operation {} is disabled",
        spec.name
    );
    spec.validate("inspect", args)?;
    use Op::*;
    match op {
        Info => information(host, prefs, args),
        Resources => resources(host, args),
        Package => package(host, args),
        Owner => owner(host, args.string("file_path")?),
        Integrity => integrity(host, args.string("package_name")?),
        Service => service(
            host,
            args.string("unit")?,
            args.optional("scope").unwrap_or("system"),
        ),
        Failed => failed(host, args.optional("scope").unwrap_or("system")),
        Logs => logs(host, args),
        Space | Inodes => storage(host, args.string("mount_id")?, op == Inodes),
        Gpu => gpu(
            host,
            args.optional("detail_level") == Some("driver_and_drm"),
        ),
        Desktop => desktop(host),
        Containers | Container => containers(host, op, args),
        _ => bail!("This is not a read-only collector"),
    }
}

fn information(host: &dyn Host, prefs: &Prefs, args: &Args) -> Result<Value> {
    let source = host.file("/etc/os-release").unwrap_or_default();
    let os = source
        .lines()
        .find_map(|l| l.strip_prefix("PRETTY_NAME="))
        .map(|s| s.trim_matches('"'))
        .unwrap_or("Linux");
    let mut obj = json!({
        "os":sanitize(os),"kernel":host.file("/proc/sys/kernel/osrelease").unwrap_or_else(|_|"unknown".to_string()),
        "arch":std::env::consts::ARCH,
        "boot_mode":if std::path::Path::new("/sys/firmware/efi").is_dir(){"UEFI"}else{"no EFI interface detected"},
        "inference_runtime":format!("Local compatible API configured for {}",prefs.model)
    });
    if let Some(fields) = args.get("fields").and_then(Value::as_array) {
        obj.as_object_mut()
            .unwrap()
            .retain(|k, _| fields.iter().any(|v| v == k));
    }
    Ok(obj)
}

fn cpu_ticks(host: &dyn Host) -> Option<(u64, u64)> {
    let stat = host.file("/proc/stat").ok()?;
    let mut row = stat.lines().next()?.split_whitespace();
    if row.next()? != "cpu" {
        return None;
    }
    // Guest counters are included in user/nice and must not be counted twice.
    let fields = row
        .take(8)
        .map(str::parse::<u64>)
        .collect::<std::result::Result<Vec<_>, _>>()
        .ok()?;
    if fields.len() < 5 {
        return None;
    }
    let total = fields.iter().try_fold(0u64, |sum, &v| sum.checked_add(v))?;
    Some((total, fields[3].checked_add(fields[4])?))
}
fn utilization(before: (u64, u64), after: (u64, u64)) -> Option<f64> {
    let elapsed = after.0.checked_sub(before.0)?;
    if elapsed == 0 {
        return None;
    }
    let idle = after.1.checked_sub(before.1)?;
    let busy = elapsed.checked_sub(idle)?;
    Some((busy as f64 * 1000.0 / elapsed as f64).round() / 10.0)
}
fn pressure(host: &dyn Host, name: &str) -> Option<f64> {
    let s = host.file(&format!("/proc/pressure/{name}")).ok()?;
    let row = s.lines().find(|l| l.starts_with("some "))?;
    let value = row
        .split_whitespace()
        .find_map(|f| f.strip_prefix("avg10="))?
        .parse()
        .ok()?;
    (0.0..=100.0).contains(&value).then_some(value)
}
fn resources(host: &dyn Host, args: &Args) -> Result<Value> {
    let ticks = cpu_ticks(host);
    let mem = host.file("/proc/meminfo")?;
    let table: HashMap<_, _> = mem
        .lines()
        .filter_map(|line| {
            let (k, v) = line.split_once(':')?;
            Some((k, v.split_whitespace().next()?.parse::<u64>().ok()?))
        })
        .collect();
    let total = *table.get("MemTotal").context("Missing RAM total")?;
    let available = *table.get("MemAvailable").context("Missing available RAM")?;
    let swap = table.get("SwapTotal").copied().unwrap_or(0);
    let load = host.file("/proc/loadavg")?;
    let cpu = load
        .split_whitespace()
        .next()
        .context("Missing load average")?
        .parse::<f64>()?;
    let th = std::thread::available_parallelism().ok().map(|v| v.get());
    let temp = (0..8)
        .find_map(|i| {
            let root = format!("/sys/class/thermal/thermal_zone{i}");
            let kind = host.file(&format!("{root}/type")).ok()?;
            if !matches!(
                kind.as_str(),
                "cpu-thermal" | "x86_pkg_temp" | "cpu_thermal" | "k10temp"
            ) {
                return None;
            }
            Some(
                host.file(&format!("{root}/temp"))
                    .ok()?
                    .parse::<f64>()
                    .ok()?
                    / 1000.0,
            )
        })
        .or_else(|| {
            (0..16).find_map(|i| {
                let root = format!("/sys/class/hwmon/hwmon{i}");
                let kind = host.file(&format!("{root}/name")).ok()?;
                if !matches!(kind.trim(), "coretemp" | "k10temp" | "zenpower") {
                    return None;
                }
                Some(
                    host.file(&format!("{root}/temp1_input"))
                        .ok()?
                        .parse::<f64>()
                        .ok()?
                        / 1000.0,
                )
            })
        });
    let usage = ticks.and_then(|before| {
        std::thread::sleep(std::time::Duration::from_millis(120));
        utilization(before, cpu_ticks(host)?)
    });
    let mut v = json!({"cpu_load_1m":cpu,"cpu_threads_available":th,"cpu_temperature_c":temp,
        "cpu_busy_pct_sample":usage,"memory_pressure_avg10_pct":pressure(host,"memory"),
        "cpu_pressure_avg10_pct":pressure(host,"cpu"),"io_pressure_avg10_pct":pressure(host,"io"),
        "ram_total_mib":total/1024,"ram_used_mib":(total/1024).saturating_sub(available/1024),
        "ram_available_mib":available/1024,
        "swap_total_mib":swap/1024, "swap_used_mib":(swap/1024).saturating_sub(table.get("SwapFree").copied().unwrap_or(0)/1024)});
    if args.get("include_vram") == Some(&Value::Bool(true)) {
        let memory = host
            .get(
                "nvidia-smi",
                &["--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            )
            .ok()
            .and_then(|s| s.lines().next()?.parse::<u64>().ok());
        v["vram_used_mib"] = json!(memory);
    }
    Ok(v)
}

fn package(host: &dyn Host, args: &Args) -> Result<Value> {
    let name = args.string("package_name")?;
    let result = host.cmd("pacman", &["-Q", "--", name])?;
    if result.code != 0 {
        ensure!(
            result.code == 1
                && !result.truncated
                && result
                    .err
                    .contains(&format!("package '{name}' was not found")),
            "Local package query failed"
        );
        return Ok(json!({"package_name":name,"installed":false,"version":null,"source":null}));
    }
    let mut words = result.out.split_whitespace();
    ensure!(
        !result.truncated && words.next() == Some(name),
        "Unexpected package returned"
    );
    let version = words.next().context("Missing package version")?;
    ensure!(
        crate::protocol::version(version) && words.next().is_none(),
        "Unexpected package version"
    );
    let mut value = json!({"package_name":name,"installed":true,"version":version,"source":null});
    if args.get("include_sync_diff") == Some(&Value::Bool(true)) {
        // Never refresh the database in a read-only check.
        if let Ok(metadata) = host.get("pacman", &["-Si", "--", name]) {
            let fields = metadata
                .lines()
                .filter_map(|l| l.split_once(':'))
                .map(|(k, v)| (k.trim(), v.trim()))
                .collect::<HashMap<_, _>>();
            if let Some(sync) = fields.get("Version") {
                value["cached_version"] = json!(sync);
                if let Ok(cmp) = host.get("vercmp", &[sync, version])
                    && let Ok(cmp) = cmp.parse::<i8>()
                {
                    value["sync_pending"] = json!(cmp > 0);
                }
            }
            value["cached_repository"] = json!(fields.get("Repository"));
        }
    }
    Ok(value)
}
fn owner(host: &dyn Host, path: &str) -> Result<Value> {
    ensure!(
        [
            "/usr/",
            "/etc/",
            "/opt/",
            "/bin/",
            "/lib/",
            "/boot/",
            "/sbin/",
            "/var/lib/"
        ]
        .iter()
        .any(|p| path.starts_with(p)),
        "Ownership checks are restricted to system package locations"
    );
    let r = host.cmd("pacman", &["-Qoq", "--", path])?;
    if r.code != 0 {
        ensure!(
            r.err.to_ascii_lowercase().contains("no package owns"),
            "Could not determine package ownership"
        );
        return Ok(json!({"file_path":path,"owner_package":null,"version":null}));
    }
    let package = r.out.trim();
    ensure!(
        crate::protocol::pkg_name(package),
        "Expected one package owner"
    );
    let info = host.get("pacman", &["-Q", "--", package])?;
    Ok(json!({"file_path":path,"owner_package":package,"version":info.split_whitespace().nth(1)}))
}
fn integrity(host: &dyn Host, name: &str) -> Result<Value> {
    let r = host.run("pacman", &["-Qkk", "--", name], 12, 65536)?;
    ensure!(
        r.code == 0 || r.code == 1,
        "Package integrity command failed"
    );
    ensure!(
        r.out.contains("total files") || r.out.contains("altered files"),
        "Missing integrity summary. Is the package installed?"
    );
    let mut changed = vec![];
    let mut missing = vec![];
    for line in r.err.lines().chain(r.out.lines()) {
        if !line.contains('/') {
            continue;
        }
        let clean = limit(&sanitize(line), 200);
        if line.contains("No such file") || line.contains("missing") {
            if missing.len() < 8 {
                missing.push(clean)
            }
        } else if changed.len() < 8 {
            changed.push(clean)
        }
    }
    let status = if r.truncated {
        "incomplete"
    } else if !missing.is_empty() {
        "missing_files"
    } else if !changed.is_empty() || r.code != 0 || !r.out.contains(", 0 altered files") {
        "review_needed"
    } else {
        "ok"
    };
    Ok(
        json!({"package_name":name,"status":status,"modified":changed,"missing":missing,"truncated":r.truncated,
        "summary":limit(&sanitize(r.out.lines().last().unwrap_or("")),240)}),
    )
}
fn package_database(host: &dyn Host) -> Result<Value> {
    let r = host.run("pacman", &["-Dk"], 15, 32768)?;
    ensure!(matches!(r.code, 0 | 1), "Package consistency check failed");
    let warnings = r.err.lines().filter(|l| !l.trim().is_empty()).count();
    let status = if r.truncated {
        "incomplete"
    } else if r.code == 0 && warnings == 0 {
        "ok"
    } else {
        "review_needed"
    };
    Ok(json!({"status":status,"warnings":warnings,"truncated":r.truncated}))
}
fn scoped(scope: &str) -> Result<&'static str> {
    match scope {
        "system" => Ok("--system"),
        "user" => Ok("--user"),
        _ => bail!("Invalid service scope"),
    }
}
fn service(host: &dyn Host, unit: &str, scope: &str) -> Result<Value> {
    let output=host.get("systemctl",&[scoped(scope)?,"show","--no-pager",
        "--property=Id,LoadState,ActiveState,SubState,Result,ExecMainStatus,NRestarts,ActiveEnterTimestampMonotonic","--",unit])?;
    let data = output
        .lines()
        .filter_map(|l| l.split_once('='))
        .collect::<HashMap<_, _>>();
    ensure!(
        data.get("LoadState").is_some_and(|s| *s != "not-found"),
        "Unknown service unit"
    );
    let state = data.get("ActiveState").context("No unit state returned")?;
    Ok(
        json!({"unit":unit,"scope":scope,"active_state":state,"sub_state":data.get("SubState").unwrap_or(&"unknown"),
        "result":data.get("Result").unwrap_or(&"unknown"),"exit_code":data.get("ExecMainStatus").and_then(|n|n.parse::<i32>().ok()),
        "load_state":data.get("LoadState"),"restart_count":data.get("NRestarts").and_then(|n|n.parse::<u64>().ok()),
        "active_since_monotonic":data.get("ActiveEnterTimestampMonotonic")}),
    )
}
fn failed(host: &dyn Host, scope: &str) -> Result<Value> {
    let output = host.get(
        "systemctl",
        &[
            scoped(scope)?,
            "list-units",
            "--state=failed",
            "--plain",
            "--no-legend",
            "--no-pager",
        ],
    )?;
    let failed = output
        .lines()
        .filter_map(|s| s.split_whitespace().next())
        .map(|s| limit(&sanitize(s), 128))
        .collect::<Vec<_>>();
    Ok(
        json!({"scope":scope,"count":failed.len(),"failed_units":failed.iter().take(16).collect::<Vec<_>>(),"truncated":failed.len()>16}),
    )
}
fn logs(host: &dyn Host, args: &Args) -> Result<Value> {
    let unit = args.string("unit")?;
    let lines = args.get("lines").and_then(Value::as_u64).unwrap_or(12);
    let priority = args.optional("severity").unwrap_or("info");
    let r = host.run(
        "journalctl",
        &[
            "--no-pager",
            "--quiet",
            "-b",
            "--output=cat",
            "--lines",
            &lines.to_string(),
            "--priority",
            priority,
            "--unit",
            unit,
        ],
        5,
        32768,
    )?;
    ensure!(r.code == 0, "No accessible journal records for this unit");
    let clean = sanitize(&r.out);
    let entries = clean
        .lines()
        .take(lines as usize)
        .map(|line| limit(line, 240))
        .collect::<Vec<_>>();
    let truncated = r.truncated
        || clean.lines().count() > lines as usize
        || clean.lines().any(|s| s.chars().count() > 240);
    Ok(
        json!({"unit":unit,"entries":entries,"truncated":truncated,"source":"current boot, accessible journal only"}),
    )
}
fn storage(host: &dyn Host, id: &str, inodes: bool) -> Result<Value> {
    let path = match id {
        "root" => "/",
        "boot" => "/boot",
        "var" => "/var",
        "home" => "/home",
        "srv" => "/srv",
        "work" => "/work",
        _ => bail!("Unknown mount"),
    };
    let usage = host.get("df", &["-B1", "--output=fstype,pcent,avail", "--", path])?;
    let mut row = usage
        .lines()
        .nth(1)
        .context("No filesystem data")?
        .split_whitespace();
    let fstype = row.next().context("No filesystem type")?;
    let used = row
        .next()
        .context("Missing usage")?
        .trim_end_matches('%')
        .parse::<u64>()?;
    let avail = row
        .next()
        .context("Missing available bytes")?
        .parse::<u64>()?;
    if !inodes {
        return Ok(
            json!({"mount_id":id,"path":path,"fstype":fstype,"used_pct":used,"avail_bytes":avail,
            "avail_gib":((avail as f64/1073741824.0)*100.0).round()/100.0}),
        );
    }
    let table = host.get("df", &["--output=itotal,iused,iavail,ipcent", "--", path])?;
    let mut row = table
        .lines()
        .nth(1)
        .context("Missing inode data")?
        .split_whitespace();
    let Some(total) = row
        .next()
        .and_then(|s| s.parse::<u64>().ok())
        .filter(|t| *t > 0)
    else {
        return Ok(
            json!({"mount_id":id,"path":path,"fstype":fstype,"fixed_inode_table":false,"disk_used_pct":used}),
        );
    };
    let consumed = row.next().context("Missing inode count")?.parse::<u64>()?;
    let free = row.next().context("Missing free inodes")?.parse::<u64>()?;
    Ok(
        json!({"mount_id":id,"path":path,"inodes_total":total,"inodes_used":consumed,"inodes_free":free,
        "inodes_used_pct":((consumed as f64*1000.0)/(total as f64)).round()/10.0,"disk_used_pct":used}),
    )
}
fn gpu(host: &dyn Host, detail: bool) -> Result<Value> {
    let mut device=if let Ok(output)=host.get("nvidia-smi",&["--query-gpu=name,driver_version,memory.used,memory.total,utilization.gpu,temperature.gpu,memory.free","--format=csv,noheader,nounits"]){
        let v=output.lines().next().context("No GPU returned")?.split(',').map(str::trim).collect::<Vec<_>>();
        ensure!(v.len()==7,"Incomplete GPU report");
        json!({"gpu":sanitize(v[0]),"driver":format!("nvidia {}",v[1]),
            "vram_used_mib":v[2].parse::<u64>().ok(),"vram_total_mib":v[3].parse::<u64>().ok(),
            "utilization_pct":v[4].parse::<u64>().ok(),"temperature_c":v[5].parse::<i32>().ok(),
            "vram_available_mib":v[6].parse::<u64>().ok()})
    }else{
        let list=host.get("lspci",&["-k"])?;
        let (line,card)=list.lines().enumerate().filter(|(_,l)|l.contains("VGA compatible controller")||
            l.contains("3D controller")||l.contains("Display controller")).min_by_key(|(_,l)|!l.contains("NVIDIA")).context("No GPU information available")?;
        let iter=list.lines().skip(line+1);
        let driver=iter.take_while(|l|l.starts_with(char::is_whitespace)).find_map(|l|l.trim().strip_prefix("Kernel driver in use: ")).unwrap_or("unknown");
        json!({"gpu":limit(&sanitize(card),220),"driver":sanitize(driver)})
    };
    if detail {
        for k in ["modeset", "fbdev"] {
            let path = format!("/sys/module/nvidia_drm/parameters/{k}");
            device[format!("nvidia_drm_{k}")] =
                json!(host.file(&path).ok().and_then(|s| match s.as_str() {
                    "Y" | "1" => Some(true),
                    "N" | "0" => Some(false),
                    _ => None,
                }));
        }
        // Driver presence alone doesn't establish compositor support.
        device["explicit_sync_supported"] = Value::Null;
    }
    Ok(device)
}
fn desktop(host: &dyn Host) -> Result<Value> {
    let version = host.get("hyprctl", &["-j", "version"])?;
    let v: Value = serde_json::from_str(&version)?;
    let backend = std::env::var("GBM_BACKEND")
        .ok()
        .map(|s| limit(&sanitize(&s), 64));
    let mut out = json!({"compositor":"hyprland","version":v.get("version").or(v.get("tag")).and_then(Value::as_str).unwrap_or("unknown"),
        "env_gbm_backend":backend,"wayland_display_present":std::env::var_os("WAYLAND_DISPLAY").is_some()});
    if let Ok(output) = host.get("hyprctl", &["-j", "getoption", "render:explicit_sync_kms"])
        && let Ok(value) = serde_json::from_str::<Value>(&output)
        && let Some(n) = value.get("int").and_then(Value::as_i64)
    {
        out["kms_explicit_sync_setting"] = json!(n)
    }
    Ok(out)
}
fn containers(host: &dyn Host, op: Op, args: &Args) -> Result<Value> {
    let socket = host.rootless_socket()?;
    if op == Op::Containers {
        let mut argv = vec![
            "--host",
            &socket,
            "ps",
            "-a",
            "--format",
            "{{.Names}}\t{{.State}}\t{{.Status}}\t{{.Label \"com.docker.compose.project\"}}",
        ];
        let label;
        if let Some(project) = args.optional("project") {
            label = format!("label=com.docker.compose.project={project}");
            argv.extend(["--filter", &label])
        }
        let output = host.get("docker", &argv)?;
        let containers=output.lines().take(30).map(|l|{
            let mut f=l.split('\t');
            json!({"name":sanitize(f.next().unwrap_or("")),"state":f.next(),"status":f.next(),"project":f.next().map(sanitize)})
        }).collect::<Vec<_>>();
        return Ok(
            json!({"containers":containers,"truncated":output.lines().count()>30,"context":"local rootless only"}),
        );
    }
    let name = args.string("container_name")?;
    let output=host.get("docker",&["--host",&socket,"inspect","--type=container","--format",
        "{{.State.Status}}\t{{if .State.Health}}{{.State.Health.Status}}{{else}}no_check{{end}}\t{{.State.ExitCode}}\t{{.RestartCount}}\t{{.State.OOMKilled}}","--",name])?;
    let parts = output.split('\t').collect::<Vec<_>>();
    ensure!(parts.len() == 5, "Incomplete container inspection");
    Ok(
        json!({"container_name":name,"state":parts[0],"health":parts[1],"exit_code":parts[2].parse::<i32>().ok(),
        "restart_count":parts[3].parse::<u32>().ok(),"oom_killed":parts[4]=="true","last_error":null,"context":"local rootless only"}),
    )
}

/// Stable, deliberately small inventory. Excludes user names, host names,
/// hardware serial numbers, logs, processes, mount paths and live usage.
pub fn inventory(host: &dyn Host, prefs: &Prefs, policy: &Policy) -> Result<String> {
    let get = |op, args: Value| inspect(host, prefs, policy, op, args.as_object().unwrap());
    let mut parts = Vec::new();
    if let Ok(info) = get(
        Op::Info,
        json!({"fields":["os","arch","kernel","boot_mode"]}),
    ) {
        for key in ["os", "arch", "kernel", "boot_mode"] {
            if let Some(val) = info[key].as_str() {
                parts.push(limit(&sanitize(val), 100))
            }
        }
    }
    if let Ok(resources) = get(Op::Resources, json!({})) {
        if let Some(total) = resources["ram_total_mib"].as_u64() {
            parts.push(format!("{total} MiB RAM"))
        }
        if let Some(threads) = resources["cpu_threads_available"].as_u64() {
            parts.push(format!("{threads} CPU threads available"))
        }
    }
    if let Ok(graphics) = get(Op::Gpu, json!({})) {
        for key in ["gpu", "driver"] {
            if let Some(val) = graphics[key].as_str() {
                parts.push(limit(&sanitize(val), 100))
            }
        }
        if let Some(size) = graphics["vram_total_mib"].as_u64() {
            parts.push(format!("{size} MiB VRAM"))
        }
    }
    for name in [
        "pacman",
        "systemd",
        "hyprland",
        "docker",
        "nvidia-utils",
        "linux",
        "linux-lts",
    ] {
        if let Ok(pkg) = get(Op::Package, json!({"package_name":name}))
            && let Some(ver) = pkg["version"].as_str()
            && crate::protocol::version(ver)
        {
            parts.push(format!("{name} {ver}"))
        }
    }
    ensure!(
        !parts.is_empty(),
        "No permitted inventory data was available"
    );
    Ok(limit(&parts.join(" · "), 1400))
}
fn brief(v: &Value) -> String {
    serde_json::to_string(v).unwrap_or_default()
}
pub fn report(host: &dyn Host, prefs: &Prefs, policy: &Policy, mode: &str) -> (String, Value) {
    use Op::*;
    let mut checks: Vec<Value> = Vec::new();
    let mut push = |name: &str, value: Result<Value>| {
        checks.push(match value{
            Ok(data)=>{
                let issue=data["ram_available_mib"].as_u64().is_some_and(|m|m<512)
                    || data["used_pct"].as_u64().is_some_and(|p|p>=90)
                    || data["inodes_used_pct"].as_f64().is_some_and(|p|p>=95.0)
                    || data["count"].as_u64().is_some_and(|c|c>0)
                    || data["status"].as_str().is_some_and(|s|s!="ok")
                    || data["active_state"]=="failed"
                    || data["memory_pressure_avg10_pct"].as_f64().is_some_and(|p|p>25.0)
                    || data["containers"].as_array().is_some_and(|a|a.iter().any(|c|c["state"]=="dead"||c["state"]=="restarting"||c["status"].as_str().is_some_and(|s|s.contains("unhealthy"))));
                json!({"check":name,"status":if issue{"attention"}else{"observed"},"evidence":data})
            },
            Err(e)=>json!({"check":name,"status":"unavailable","reason":limit(&sanitize(&e.to_string()),220)})
        })
    };
    let mut inspect_one = |name: &str, op: Op, args: Value| {
        push(
            name,
            inspect(host, prefs, policy, op, args.as_object().unwrap()),
        )
    };
    if matches!(mode, "quick" | "full") {
        inspect_one("Memory and load", Resources, json!({}));
    }
    if matches!(mode, "quick" | "full" | "boot") {
        inspect_one("Failed services", Failed, json!({}));
    }
    if matches!(mode, "quick" | "full" | "storage") {
        let ids: &[&str] = if mode == "quick" {
            &["root"]
        } else {
            &["root", "home", "var", "boot"]
        };
        for id in ids {
            inspect_one(&format!("Space · {id}"), Space, json!({"mount_id":id}));
            inspect_one(&format!("Inodes · {id}"), Inodes, json!({"mount_id":id}));
        }
    }
    if matches!(mode, "full" | "boot") {
        inspect_one("System", Info, json!({}));
    }
    if matches!(mode, "full" | "gpu") {
        inspect_one("Graphics", Gpu, json!({"detail_level":"driver_and_drm"}));
    }
    if matches!(mode, "full" | "desktop") {
        inspect_one("Desktop", Desktop, json!({"compositor":"hyprland"}));
        for unit in [
            "pipewire.service",
            "wireplumber.service",
            "xdg-desktop-portal.service",
        ] {
            inspect_one(unit, Service, json!({"unit":unit,"scope":"user"}))
        }
    }
    if matches!(mode, "full" | "docker") {
        inspect_one("Docker", Containers, json!({}));
    }
    if mode == "full" {
        for pkg in ["pacman", "systemd", "hyprland"] {
            inspect_one(
                &format!("Integrity · {pkg}"),
                Integrity,
                json!({"package_name":pkg}),
            )
        }
        for unit in ["nftables.service", "firewalld.service"] {
            inspect_one(unit, Service, json!({"unit":unit}))
        }
    }
    if mode == "full" && policy.permits("packages.integrity") {
        push("Package database", package_database(host));
    }
    if matches!(mode, "full" | "boot") && policy.permits("system.information") {
        push(
            "Boot timing",
            host.get("systemd-analyze", &["time", "--no-pager"])
                .map(|s| json!({"timing":limit(&sanitize(&s),400)})),
        );
    }
    let warnings = checks.iter().filter(|v| v["status"] == "attention").count();
    let unavailable = checks
        .iter()
        .filter(|v| v["status"] == "unavailable")
        .count();
    let when = epoch();
    let mut report = format!(
        "Nautical {mode} · {when} UTC (Unix seconds)\n{} checks · {warnings} need attention · {unavailable} unavailable",
        checks.len()
    );
    for row in &checks {
        let summary = if let Some(reason) = row["reason"].as_str() {
            reason.to_owned()
        } else {
            row["evidence"]
                .as_object()
                .unwrap()
                .iter()
                .filter(|(_, v)| !v.is_null())
                .map(|(k, v)| {
                    format!(
                        "{} {}",
                        k.replace('_', " "),
                        v.as_str().map(str::to_owned).unwrap_or_else(|| brief(v))
                    )
                })
                .collect::<Vec<_>>()
                .join(" · ")
        };
        report.push_str(&format!(
            "\n\n{} [{}]\n{}",
            row["check"].as_str().unwrap(),
            row["status"].as_str().unwrap(),
            limit(&summary, 540)
        ))
    }
    (
        report,
        json!({"mode":mode,"timestamp":when,"attention":warnings,"unavailable":unavailable,"checks":checks}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::host::fixture::Fake;
    #[test]
    fn df_parsing() -> Result<()> {
        let h = Fake::default()
            .with(
                "df -B1 --output=fstype,pcent,avail -- /work",
                "Type Use% Avail\next4 12% 10737418240",
            )
            .with(
                "df --output=itotal,iused,iavail,ipcent -- /work",
                "Inodes IUsed IFree IUse%\n1000 1000 0 100%",
            );
        let v = storage(&h, "work", true)?;
        assert_eq!(v["inodes_free"], 0);
        assert_eq!(v["disk_used_pct"], 12);
        Ok(())
    }
    #[test]
    fn read_only_even_on_failure() {
        let h = Fake::default()
            .file_with(
                "/proc/meminfo",
                "MemTotal: 1048576 kB\nMemAvailable: 4096 kB",
            )
            .file_with("/proc/loadavg", "2.20 1.5 0.95 1/2 1000");
        let (_, r) = report(&h, &Prefs::default(), &Policy::default(), "quick");
        assert_eq!(r["attention"], 1);
        assert_eq!(r["unavailable"], 3);
    }
    #[test]
    fn sampled_cpu_and_memory_pressure() {
        let h = Fake::default()
            .file_with("/proc/stat", "cpu 100 80 250 300 40 20 10 10 8 6")
            .file_with(
                "/proc/pressure/memory",
                "some avg10=2.23 avg60=1.25 total=1000",
            );
        assert_eq!(cpu_ticks(&h), Some((810, 340)));
        assert_eq!(pressure(&h, "memory"), Some(2.23));
        assert_eq!(utilization((810, 340), (910, 360)), Some(80.0));
        assert!(utilization((810, 340), (800, 350)).is_none());
    }
}
