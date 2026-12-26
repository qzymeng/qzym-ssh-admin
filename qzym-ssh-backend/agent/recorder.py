"""Keep typeahead on the SSH tty until tlog has finished setting up its tty."""

import errno
import os
import pty
import select
import signal
import sys
import termios
import tty


def relay(master, ready):
    # A bounded buffer in each direction. No command parsing or input logging.
    os.set_blocking(master, False)
    incoming = outgoing = b""
    while True:
        readers = []
        if len(outgoing) < 65536:
            readers.append(master)
        if ready is not None:
            readers.append(ready)
        elif len(incoming) < 65536:
            readers.append(0)
        writers = ([master] if incoming else []) + ([1] if outgoing else [])
        readable, writable, _ = select.select(readers, writers, [])
        if ready in readable:
            if not os.read(ready, 32):
                return
            ready = None
        if 1 in writable:
            outgoing = outgoing[os.write(1, outgoing[:4096]) :]
        if master in writable:
            try:
                incoming = incoming[os.write(master, incoming) :]
            except BlockingIOError:
                pass
        if 0 in readable:
            chunk = os.read(0, 16384)
            if not chunk:
                return
            incoming += chunk
        if master in readable:
            try:
                chunk = os.read(master, 16384)
            except BlockingIOError:
                continue
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                chunk = b""
            if not chunk:
                while outgoing:
                    outgoing = outgoing[os.write(1, outgoing) :]
                return
            outgoing += chunk


def record(command):
    settings = termios.tcgetattr(0)
    ready, notify = os.pipe()
    pid, master = pty.fork()
    if not pid:
        os.close(ready)
        os.set_inheritable(notify, True)
        termios.tcsetattr(0, termios.TCSANOW, settings)
        os.execv(command[0], [command[0], f"--semaphore=/proc/self/fd/{notify}", *command[1:]])

    os.close(notify)

    def resize(*_):
        termios.tcsetwinsize(master, termios.tcgetwinsize(0))

    try:
        signal.signal(signal.SIGWINCH, resize)
        resize()
        # TCSAFLUSH here would discard the very first line sent by 1Panel.
        tty.setraw(0, termios.TCSANOW)
        relay(master, ready)
    finally:
        signal.signal(signal.SIGWINCH, signal.SIG_DFL)
        os.close(ready)
        os.close(master)
        termios.tcsetattr(0, termios.TCSANOW, settings)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


if __name__ == "__main__":
    sys.exit(
        record(
            [
                "/usr/bin/tlog-rec",
                "--writer=journal",
                "--log-input=off",
                "--log-output=on",
                "--",
                "/bin/bash",
                "-l",
            ]
        )
    )
