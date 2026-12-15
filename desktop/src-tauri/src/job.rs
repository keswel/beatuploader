//! The sidecar's Windows Job Object. Whatever the sidecar starts (ffmpeg, an
//! FL Studio it opened to render) is in the job too, so it ends with the
//! sidecar: killing only the sidecar would leave them running, holding files
//! an update replaces. The job is kill-on-close, so this also holds when the
//! shell itself crashes. Something meant to outlive the app (the browser it
//! opens) must break away from the job.

use std::os::windows::io::AsRawHandle;
use std::process::Child;

use windows_sys::Win32::Foundation::{CloseHandle, HANDLE, INVALID_HANDLE_VALUE};
use windows_sys::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, Thread32First, Thread32Next, TH32CS_SNAPTHREAD, THREADENTRY32,
};
use windows_sys::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
    SetInformationJobObject, TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    JOB_OBJECT_LIMIT_BREAKAWAY_OK, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
};
use windows_sys::Win32::System::Threading::{OpenThread, ResumeThread, THREAD_SUSPEND_RESUME};

pub struct Job(HANDLE);

// A kernel handle, usable from any thread.
unsafe impl Send for Job {}

impl Job {
    /// Put `child`, spawned with `CREATE_SUSPENDED` so that nothing it starts
    /// can escape, in a new kill-on-close job.
    pub fn assign(child: &Child) -> Result<Job, String> {
        unsafe {
            let handle = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if handle.is_null() {
                return Err(failed("CreateJobObject"));
            }
            let job = Job(handle);
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            // Breakaway only lets out a process started with
            // CREATE_BREAKAWAY_FROM_JOB: the sidecar's browser opener.
            info.BasicLimitInformation.LimitFlags =
                JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK;
            if SetInformationJobObject(
                job.0,
                JobObjectExtendedLimitInformation,
                &info as *const _ as *const _,
                std::mem::size_of_val(&info) as u32,
            ) == 0
            {
                return Err(failed("SetInformationJobObject"));
            }
            if AssignProcessToJobObject(job.0, child.as_raw_handle() as HANDLE) == 0 {
                return Err(failed("AssignProcessToJobObject"));
            }
            Ok(job)
        }
    }

    /// End every process in the job: the sidecar and all it started.
    pub fn terminate(&self) {
        unsafe { TerminateJobObject(self.0, 1) };
    }
}

impl Drop for Job {
    fn drop(&mut self) {
        unsafe { CloseHandle(self.0) };
    }
}

fn failed(call: &str) -> String {
    format!("{call}: {}", std::io::Error::last_os_error())
}

/// Let a process spawned with `CREATE_SUSPENDED` run (std keeps no handle to
/// its first thread).
pub fn resume(pid: u32) -> Result<(), String> {
    unsafe {
        let snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0);
        if snapshot == INVALID_HANDLE_VALUE {
            return Err(failed("CreateToolhelp32Snapshot"));
        }
        let mut entry: THREADENTRY32 = std::mem::zeroed();
        entry.dwSize = std::mem::size_of::<THREADENTRY32>() as u32;
        let mut resumed = false;
        let mut more = Thread32First(snapshot, &mut entry) != 0;
        while more {
            if entry.th32OwnerProcessID == pid {
                let thread = OpenThread(THREAD_SUSPEND_RESUME, 0, entry.th32ThreadID);
                if !thread.is_null() {
                    resumed |= ResumeThread(thread) != u32::MAX;
                    CloseHandle(thread);
                }
            }
            more = Thread32Next(snapshot, &mut entry) != 0;
        }
        CloseHandle(snapshot);
        if resumed {
            Ok(())
        } else {
            Err(format!("no thread of process {pid} could be resumed"))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Read;
    use std::os::windows::process::CommandExt;
    use std::process::{Command, Stdio};
    use std::time::{Duration, Instant};
    use windows_sys::Win32::System::Threading::CREATE_SUSPENDED;

    /// A stand-in sidecar: cmd, with a ping as the child it started. The
    /// ping holds cmd's stdout, so reading it to the end returns only once
    /// the ping is gone too.
    fn sidecar_with_a_child() -> (Child, Job) {
        let child = Command::new("cmd")
            .args(["/c", "ping -n 30 127.0.0.1"])
            .stdout(Stdio::piped())
            .creation_flags(CREATE_SUSPENDED)
            .spawn()
            .unwrap();
        let job = Job::assign(&child).unwrap();
        resume(child.id()).unwrap();
        std::thread::sleep(Duration::from_millis(500));
        (child, job)
    }

    fn seconds_until_its_child_is_gone(child: &mut Child) -> u64 {
        let start = Instant::now();
        let _ = child.stdout.take().unwrap().read_to_end(&mut Vec::new());
        start.elapsed().as_secs()
    }

    #[test]
    fn terminating_the_job_ends_what_the_sidecar_started() {
        let (mut child, job) = sidecar_with_a_child();
        job.terminate();
        assert!(seconds_until_its_child_is_gone(&mut child) < 5);
    }

    #[test]
    fn closing_the_job_ends_it_too_as_when_the_shell_dies() {
        let (mut child, job) = sidecar_with_a_child();
        drop(job);
        assert!(seconds_until_its_child_is_gone(&mut child) < 5);
    }

    #[test]
    fn killing_only_the_sidecar_leaves_its_child_running() {
        // What stop_backend did before the job: the ping outlives cmd.
        let (mut child, job) = sidecar_with_a_child();
        child.kill().unwrap();
        let _ = child.wait();
        let mut out = child.stdout.take().unwrap();
        let reader = std::thread::spawn(move || out.read_to_end(&mut Vec::new()));
        std::thread::sleep(Duration::from_secs(3));
        assert!(!reader.is_finished());
        job.terminate();
        let _ = reader.join();
    }
}
