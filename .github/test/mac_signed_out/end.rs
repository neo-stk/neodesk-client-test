//! Ends a session with the app's own code (session_mark.rs and console_lock.rs
//! of neodesk-client, copied next to this file):
//!
//!   end now                         the kernel's clock, for <since>
//!   end can <session>               whether it could be ended
//!   end <session> <user ID> <since> [not-last]
#[allow(dead_code)]
mod console_lock;
#[allow(dead_code)]
mod session_mark;
use session_mark::{Noted, Program, Programs, Screen};
use std::{io, process::Command, time::Duration};

#[repr(C)]
#[derive(Default)]
struct Info {
    pid: i32,
    auid: u32,
    mask: [u32; 2],
    port: i32,
    kind: u32,
    addr: [u32; 4],
    asid: i32,
    flags: u64,
}

extern "C" {
    fn auditon(cmd: i32, data: *mut Info, length: u32) -> i32;
    fn proc_listallpids(buffer: *mut i32, size: i32) -> i32;
    fn proc_pidinfo(pid: i32, flavor: i32, arg: u64, buffer: *mut u32, size: i32) -> i32;
    fn proc_pid_rusage(pid: i32, flavor: i32, buffer: *mut u64) -> i32;
    fn mach_absolute_time() -> u64;
    fn kill(pid: i32, signal: i32) -> i32;
}

struct Mac;

fn gone_or() -> io::Result<Option<Program>> {
    let err = io::Error::last_os_error();
    if err.raw_os_error() == Some(3) { Ok(None) } else { Err(err) }
}

impl Programs for Mac {
    fn pids(&self) -> io::Result<Vec<i32>> {
        let mut pids = vec![0i32; 1 << 17];
        let count = unsafe { proc_listallpids(pids.as_mut_ptr(), (pids.len() * 4) as i32) };
        if count <= 0 {
            return Err(io::Error::last_os_error());
        }
        pids.truncate(count as usize);
        Ok(pids)
    }
    fn about(&self, pid: i32) -> io::Result<Option<Program>> {
        let mut audit = Info { pid, ..Default::default() };
        // struct proc_bsdinfo and struct rusage_info_v0, as numbers
        let (mut info, mut usage) = ([0u32; 34], [0u64; 12]);
        unsafe {
            if auditon(28, &mut audit, std::mem::size_of::<Info>() as u32) != 0 {
                return gone_or();
            }
            if proc_pidinfo(pid, 3, 0, info.as_mut_ptr(), 136) != 136 {
                return gone_or();
            }
            let read = proc_pid_rusage(pid, 0, usage.as_mut_ptr()) == 0;
            // pbi_comm, the program's short name
            let comm: Vec<u8> = info[12..16].iter().flat_map(|part| part.to_ne_bytes()).collect();
            Ok(Some(Program {
                session: audit.asid,
                parent: info[4] as i32,
                remote: audit.addr != [0; 4],
                sshd: info[7] == 0 && comm.starts_with(b"sshd"),
                account: info[7],
                began: read.then_some(usage[10]),
            }))
        }
    }
    fn at_screen(&self) -> Option<Screen> {
        let out = Command::new("/usr/sbin/ioreg").args(["-n", "Root", "-d1"]).output().ok()?;
        let (sessions, accounts) = console_lock::audit_sessions(&String::from_utf8_lossy(&out.stdout))?.into_iter().unzip();
        Some(Screen { sessions, accounts })
    }
    fn now(&self) -> u64 {
        unsafe { mach_absolute_time() }
    }
    fn stop(&self, pid: i32) {
        unsafe { kill(pid, 17) };
    }
    fn kill(&self, pid: i32) {
        unsafe { kill(pid, 9) };
    }
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let number = |at: usize| args.get(at).and_then(|text| text.parse::<u64>().ok()).expect("see the top of end.rs");
    if args[0] == "now" {
        return println!("{}", Mac.now());
    }
    let began = std::time::Instant::now();
    let said = if args[0] == "can" {
        session_mark::can_be_ended(&Mac, number(1) as i32)
    } else {
        let note = Noted { file: "x".into(), session: number(0) as i32, opener: 2, account: number(1) as u32, since: number(2) };
        session_mark::end(&Mac, &note, args.get(3).is_none(), || std::thread::sleep(Duration::from_millis(20)))
    };
    println!("{said:?} after {:?}, at the screen {:?}", began.elapsed(), Mac.at_screen());
    std::process::exit(said.is_err() as i32);
}
