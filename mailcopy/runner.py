"""Runs jobs, several mailboxes at the same time."""
import threading
import traceback

from . import core
from .store import Reporter, now


def execute(store, job, stop):
    """Runs one job and returns (status, message)."""
    reporter = Reporter(store, job["id"])
    try:
        source, target = core.connect(store, job, stop)
        if job["action"] == "check":
            core.check(source, reporter, job["only_folder"], job["skip_trash"])
            return "checked", ""
        core.transfer(source, target, store, reporter, job["only_folder"], job["skip_trash"], job["target_root"],
                      job["move"], validate_only=job["action"] == "validate")
        n = store.read("SELECT COUNT(*) FROM error WHERE job=?", job["id"])[0][0]
        return "done", f"Problems: {n}, see errors" if n else ""
    except core.Stopped:
        return "stopped", ""
    except core.GraphError as e:
        return "failed", str(e)
    except Exception as e:      # a broken job must not take the others down
        traceback.print_exc()
        return "failed", f"Unexpected error: {type(e).__name__}"


class Runner:
    def __init__(self, store, max_parallel=0):
        self.store, self.max_parallel = store, max_parallel     # 0 = unlimited
        self.running, self.lock, self.closing = {}, threading.RLock(), False
        # Resume after a container restart.
        store.write("UPDATE job SET status='waiting' WHERE status='running'")
        self.schedule()

    def start(self, job_id, action):
        with self.lock:
            if job_id not in self.running:
                self.store.write("UPDATE job SET status='waiting', action=?, message='' WHERE id=?", action, job_id)
        self.schedule()

    def stop(self, job_id):
        with self.lock:
            if job_id in self.running:
                self.running[job_id][1].set()
            else:
                self.store.write("UPDATE job SET status='stopped' WHERE id=? AND status='waiting'", job_id)

    def delete(self, job_id):
        with self.lock:
            if job_id not in self.running:
                self.store.delete_job(job_id)

    @staticmethod
    def mailboxes(job):
        return {(job["source_tenant"], job["source"]), (job["target_tenant"], job["target"])}

    def schedule(self):
        with self.lock:
            for job in self.store.read("SELECT * FROM job WHERE status='waiting' ORDER BY id"):
                if self.closing or (self.max_parallel and len(self.running) >= self.max_parallel):
                    return
                # Never two jobs on the same mailbox: that would create duplicates.
                busy = set().union(*(self.mailboxes(j) for j, _, _ in self.running.values()))
                if self.mailboxes(job) & busy:
                    continue
                stop = threading.Event()
                thread = threading.Thread(target=self._run, args=(job, stop), daemon=True)
                self.running[job["id"]] = (job, stop, thread)
                self.store.write("UPDATE job SET status='running', message='', started=?, ended=NULL WHERE id=?",
                                 now(), job["id"])
                thread.start()

    def _run(self, job, stop):
        status, message = execute(self.store, job, stop)
        with self.lock:
            if status == "stopped" and self.closing:
                status = "waiting"
            self.store.write("UPDATE job SET status=?, message=?, ended=? WHERE id=?", status, message, now(), job["id"])
            del self.running[job["id"]]
        self.schedule()

    def close(self):
        with self.lock:
            self.closing = True
            threads = []
            for _, stop, thread in self.running.values():
                stop.set()
                threads.append(thread)
        for thread in threads:
            thread.join(50)
