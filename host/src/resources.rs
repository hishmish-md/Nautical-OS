//! Aggregate kernel counters only. No process directories or user files.
use crate::commands::{self, Check, Missing};
use std::{fs, mem::MaybeUninit, path::Path, thread, time::Duration};

#[derive(Debug, Clone, Copy)]
pub struct Usage {
    pub used: u64,
    pub available: u64,
}
impl Usage {
    pub fn percent(self) -> Option<f64> {
        let total = self.used.checked_add(self.available)?;
        (total > 0).then(|| self.used as f64 * 100.0 / total as f64)
    }
}
pub fn gib(bytes: u64) -> String {
    format!("{:.1} GiB", bytes as f64 / 1_073_741_824.)
}

#[derive(Debug, Clone, Copy)]
struct Cpu {
    total: u64,
    idle: u64,
    logical: usize,
}
impl Cpu {
    fn parse(raw: &str) -> Option<Self> {
        let mut cols = raw.lines().next()?.split_whitespace();
        if cols.next()? != "cpu" {
            return None;
        }
        // guest and guest_nice are already counted in user and nice.
        let fields = cols
            .take(8)
            .map(str::parse::<u64>)
            .collect::<Result<Vec<_>, _>>()
            .ok()?;
        if fields.len() < 4 {
            return None;
        }
        let total = fields
            .iter()
            .try_fold(0u64, |sum, value| sum.checked_add(*value))?;
        let idle = fields[3].checked_add(*fields.get(4).unwrap_or(&0))?;
        let logical = raw
            .lines()
            .filter(|line| {
                line.strip_prefix("cpu")
                    .and_then(|v| v.as_bytes().first())
                    .is_some_and(u8::is_ascii_digit)
            })
            .count();
        Some(Self {
            total,
            idle,
            logical,
        })
    }
    fn delta(self, later: Self) -> Option<f64> {
        let available = later.idle.checked_sub(self.idle)?;
        let used = later
            .total
            .checked_sub(self.total)?
            .checked_sub(available)?;
        Usage { used, available }.percent()
    }
    fn read() -> Option<Self> {
        Self::parse(&fs::read_to_string("/proc/stat").ok()?)
    }
}

fn memory(raw: &str) -> Option<Usage> {
    let value = |key: &str| -> Option<u64> {
        let line = raw.lines().find_map(|v| v.strip_prefix(key))?;
        let mut parts = line.split_whitespace();
        let count = parts.next()?.parse::<u64>().ok()?;
        if parts.next() != Some("kB") {
            return None;
        }
        count.checked_mul(1024)
    };
    let available = value("MemAvailable:")?;
    let used = value("MemTotal:")?.checked_sub(available)?;
    Some(Usage { used, available })
}

fn storage() -> Option<Usage> {
    let mut data = MaybeUninit::<libc::statvfs>::uninit();
    // SAFETY: the root path is a valid C string. On success statvfs fills
    // the supplied structure, which remains unobserved on failure.
    let stats = unsafe {
        if libc::statvfs(c"/".as_ptr(), data.as_mut_ptr()) != 0 {
            return None;
        }
        data.assume_init()
    };
    let size = stats.f_frsize;
    // Reserved blocks are unavailable to a regular user. Match df's denominator.
    Some(Usage {
        used: stats
            .f_blocks
            .checked_sub(stats.f_bfree)?
            .checked_mul(size)?,
        available: stats.f_bavail.checked_mul(size)?,
    })
}
fn root_btrfs() -> Option<bool> {
    let mut data = MaybeUninit::<libc::statfs>::uninit();
    // SAFETY: statfs initializes its output only on the successful path.
    unsafe {
        if libc::statfs(c"/".as_ptr(), data.as_mut_ptr()) != 0 {
            return None;
        }
        Some(data.assume_init().f_type == 0x9123683e)
    }
}

pub struct Resources {
    pub cpu: Option<f64>,
    pub logical: Option<usize>,
    pub memory: Option<Usage>,
    pub storage: Option<Usage>,
    pub uptime: Option<u64>,
}
impl Resources {
    pub fn collect() -> Self {
        let start = Cpu::read();
        thread::sleep(Duration::from_millis(320));
        let finish = Cpu::read();
        let cpu = start.zip(finish).and_then(|(a, b)| a.delta(b));
        let memory = fs::read_to_string("/proc/meminfo")
            .ok()
            .and_then(|s| memory(&s));
        let uptime = fs::read_to_string("/proc/uptime")
            .ok()
            .and_then(|s| s.split('.').next()?.parse::<u64>().ok());
        Self {
            cpu,
            logical: finish.map(|c| c.logical).filter(|n| *n > 0),
            memory,
            storage: storage(),
            uptime,
        }
    }
    pub fn uptime_label(&self) -> String {
        match self.uptime {
            Some(n) if n >= 86400 => format!("{} d {} h", n / 86400, n % 86400 / 3600),
            Some(n) if n >= 3600 => format!("{} h {} min", n / 3600, n % 3600 / 60),
            Some(n) => format!("{} min", n / 60),
            None => "Unavailable".into(),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Snapshots {
    Count(usize),
    OtherFilesystem,
    NotConfigured,
    Unknown,
}

fn count_numeric_directories(dir: &Path) -> Check<usize> {
    let metadata = fs::symlink_metadata(dir).map_err(|e| {
        if e.kind() == std::io::ErrorKind::NotFound {
            Missing::Absent
        } else {
            Missing::Access
        }
    })?;
    if !metadata.is_dir() {
        return Err(Missing::Access);
    }
    let mut count = 0;
    for (index, entry) in fs::read_dir(dir).map_err(|_| Missing::Access)?.enumerate() {
        if index >= 4096 {
            return Err(Missing::Invalid);
        }
        let entry = entry.map_err(|_| Missing::Access)?;
        if entry
            .file_name()
            .to_str()
            .filter(|s| s.bytes().all(|b| b.is_ascii_digit()))
            .and_then(|s| s.parse::<u64>().ok())
            .is_some_and(|n| n > 0)
            && entry.file_type().is_ok_and(|t| t.is_dir())
        {
            count += 1;
        }
    }
    Ok(count)
}

pub struct Recovery {
    pub snapshots: Snapshots,
    pub snapper: bool,
    pub rsync: bool,
}
impl Recovery {
    pub fn collect() -> Self {
        let snapshots = match root_btrfs() {
            Some(false) => Snapshots::OtherFilesystem,
            Some(true) => match count_numeric_directories(Path::new("/.snapshots")) {
                Ok(n) => Snapshots::Count(n),
                Err(Missing::Absent) => Snapshots::NotConfigured,
                _ => Snapshots::Unknown,
            },
            None => Snapshots::Unknown,
        };
        Self {
            snapshots,
            snapper: commands::installed("/usr/bin/snapper"),
            rsync: commands::installed("/usr/bin/rsync"),
        }
    }
    pub fn summary(&self) -> String {
        match self.snapshots {
            Snapshots::Count(1) => "1 snapshot folder visible".into(),
            Snapshots::Count(n) => format!("{n} snapshot folders visible"),
            Snapshots::OtherFilesystem => "Root is not Btrfs".into(),
            Snapshots::NotConfigured => "No root snapshot directory".into(),
            Snapshots::Unknown => "Snapshots unavailable".into(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn aggregate_cpu_math() {
        let a = Cpu::parse("cpu  100 5 20 500 12 1 0 0 30 4\ncpu0 1\ncpu1 2").unwrap();
        let b = Cpu::parse("cpu  120 5 20 570 22 1 0 0 52 8").unwrap();
        assert_eq!(a.logical, 2);
        assert_eq!(a.delta(b), Some(20.0));
        assert!(b.delta(a).is_none());
        assert!(b.delta(b).is_none());
        assert!(Cpu::parse("cpu0 test").is_none());
    }
    #[test]
    fn cached_memory_is_available() {
        let reading = memory("MemTotal: 2048 kB\nMemFree: 12 kB\nMemAvailable: 1024 kB").unwrap();
        assert_eq!(reading.percent(), Some(50.0));
        assert!(memory("MemTotal: 1 kB\nMemAvailable: 4096 kB").is_none());
        assert!(memory("MemTotal: 123 kB").is_none());
    }
    #[test]
    fn count_only_directories() {
        let dir = tempfile::tempdir().unwrap();
        for name in ["1", "93", "0", "+2", "config"] {
            fs::create_dir(dir.path().join(name)).unwrap();
        }
        fs::write(dir.path().join("35"), "").unwrap();
        std::os::unix::fs::symlink(dir.path(), dir.path().join("300")).unwrap();
        assert_eq!(count_numeric_directories(dir.path()), Ok(2));
        assert_eq!(
            count_numeric_directories(&dir.path().join("300")),
            Err(Missing::Access)
        );
    }
}
