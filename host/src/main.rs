//! Optional Nautical workstation overview. Each refresh is an independent,
//! bounded local observation. There are no timers, daemons or saved reports.
mod art;
mod commands;
mod graphics;
mod inventory;
mod resources;
mod ui;

use commands::{Check, Scope};
use gtk::glib;
use inventory::{UnitSet, Workbench};
use resources::{Recovery, Resources, gib};
use std::thread;

pub struct Overview {
    pub resources: Resources,
    pub system: UnitSet,
    pub user: UnitSet,
    pub recovery: Recovery,
    pub tools: Check<Workbench>,
    pub docker_cli: bool,
}

impl Overview {
    fn collect() -> Self {
        thread::scope(|pool| {
            let system = pool.spawn(|| UnitSet::read(Scope::System));
            let user = pool.spawn(|| UnitSet::read(Scope::User));
            let tools = pool.spawn(Workbench::read);
            let recovery = Recovery::collect();
            let resources = Resources::collect();
            Self {
                resources,
                system: system.join().expect("system probes"),
                user: user.join().expect("session probes"),
                recovery,
                tools: tools.join().expect("workbench status"),
                docker_cli: commands::installed(commands::DOCKER_PATH),
            }
        })
    }
    fn units(&self, scope: Scope) -> &UnitSet {
        match scope {
            Scope::System => &self.system,
            Scope::User => &self.user,
        }
    }
    fn tool_summary(&self) -> String {
        self.tools
            .as_ref()
            .map(|wb| wb.summary())
            .unwrap_or_else(|e| format!("Workbench · {}", e.text()))
    }
    fn print(&self) {
        println!(
            "Nautical Host · local overview\nUptime  {}",
            self.resources.uptime_label()
        );
        match self.resources.cpu {
            Some(p) => println!("CPU  {p:.1}% in use"),
            None => println!("CPU  Unavailable"),
        }
        for (name, reading) in [
            ("RAM", self.resources.memory),
            ("Root filesystem", self.resources.storage),
        ] {
            match reading {
                Some(v) => println!(
                    "{name}  {} used · {} available",
                    gib(v.used),
                    gib(v.available)
                ),
                None => println!("{name}  Unavailable"),
            }
        }
        println!(
            "System  {}\nYour session  {}\nFirewall services  {}",
            self.system.failures(),
            self.user.failures(),
            self.system.firewall_summary()
        );
        println!(
            "{}\nBackup utility  {}\nDeveloper tools  {}",
            self.recovery.summary(),
            if self.recovery.rsync {
                "rsync installed"
            } else {
                "rsync unavailable"
            },
            self.tool_summary()
        );
        if self.docker_cli {
            println!("Open Containers in Nautical Host to check access to local Docker services.");
        }
    }
}
fn main() -> glib::ExitCode {
    let args = std::env::args_os().skip(1).collect::<Vec<_>>();
    let Some(arg) = args.first() else {
        return ui::run();
    };
    if args.len() == 1 {
        if arg == "--text" {
            Overview::collect().print();
            return glib::ExitCode::SUCCESS;
        }
        if arg == "--version" {
            println!("Nautical Host {}", env!("CARGO_PKG_VERSION"));
            return glib::ExitCode::SUCCESS;
        }
        if arg == "--help" || arg == "-h" {
            println!(
                "Usage: nautical-host [--text | --version | --help]\nShow a local host overview. --text prints an aggregate summary without querying Docker."
            );
            return glib::ExitCode::SUCCESS;
        }
    }
    eprintln!("Run nautical-host --help to see available options.");
    glib::ExitCode::from(2)
}
