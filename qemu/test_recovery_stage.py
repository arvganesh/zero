"""Generated newc and console fixtures. No device or vendor inputs."""
import stat
import unittest

from . import recovery_stage as trial


def record(name, mode, data):
    fields = (1, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name)+1, 0)
    header = b"070701" + b"".join(b"%08x" % n for n in fields) + name + b"\0"
    return header + bytes(-len(header) % 4) + data + bytes(-len(data) % 4)


EXE = stat.S_IFREG | 0o755
LINK = stat.S_IFLNK | 0o777
BODY = b"\x7fELF\x01\x01" + bytes(60) + trial.PROMPT
INIT = record(b"init", LINK, trial.PROGRAM)
APP = record(trial.PROGRAM, EXE, BODY)
END = record(b"TRAILER!!!", 0, b"")


class RecoveryStage(unittest.TestCase):
    def test_program_and_exact_init_link(self):
        trial._check_initrd(APP + INIT + END + bytes(12))
        trial._check_initrd(INIT + APP + END)
        for bad in (APP + END, INIT + END, APP + INIT, INIT + INIT + APP + END,
                    INIT + APP + APP + END, APP + INIT + END + b"next", INIT + APP + END[:-1],
                    record(b"init", EXE, trial.PROGRAM) + APP + END,
                    record(b"init", LINK, b"other") + APP + END,
                    INIT + record(trial.PROGRAM, stat.S_IFREG | 0o600, BODY) + END,
                    INIT + record(trial.PROGRAM, EXE, BODY[1:]) + END,
                    INIT + record(trial.PROGRAM, EXE, BODY[:12]) + record(b"other", EXE, BODY) + END,
                    INIT + APP + record(b"other", EXE, trial.PROMPT) + END,
                    INIT + record(b"b\0x", EXE, BODY[:10]) + APP + END,
                    APP[:54] + b"FFFFFFFF" + APP[62:] + INIT + END,
                    INIT[:94] + b"00000000" + INIT[102:] + APP + END):
            with self.subTest(size=len(bad)), self.assertRaises(ValueError):
                trial._check_initrd(bad)

    def test_order_after_kernel_and_init_before_mount(self):
        rows = [b"Starting kernel ...", trial.INIT, trial.PROMPT, trial.stock.LOOP]
        self.assertIs(trial.after_init(b"\r\n".join(rows)), True)
        for i in range(4):
            for wrong in (rows[:i]+rows[i+1:], rows[:i]+[rows[i]]+rows[i:], rows[1:]+rows[:1]):
                with self.assertRaises(RuntimeError):
                    trial.after_init(b"\r\n".join(wrong))
        with self.assertRaises(RuntimeError):
            trial.after_init(b"\n".join([rows[0], rows[2], rows[1], rows[3]]))
