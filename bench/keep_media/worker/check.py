"""Exercise F6 with no media. Check the draft and the answer from screen pixels."""

from bench.portable_boot.observe import wait


def count_trial(vm):
    results = []

    def expect(data, status):
        def visible(s):
            x = (s.w - 576) // 2
            step = (s.h - 165) // 12
            return s.says(16, s.h - 17, status.ljust(78)) and all(
                s.says(x, 100 + i * step, line.ljust(4), size=2)
                for i, line in enumerate((data + "\n").split("\n")[:2])
            )

        wait(vm.capture, visible, status)

    def count(data, report, method):
        vm.press("f6")
        status = f"F6  Count draft    {report}    Checked locally ({method})"
        expect(data, status)
        results.append({"draft": data, "report": report, "method": method})
        return status

    def edit(data, *keys):
        vm.press(*keys)
        expect(data, "F6  Count draft    Draft changed. Count again.")

    expect("", "F6  Count draft")
    count("", "0 characters / 0 lines", "full")
    edit("s", "s")
    count("s", "1 character / 1 line", "full")
    edit("s\n", "ret")
    count("s\n", "2 characters / 1 line", "extended")
    edit("s\nb", "b")
    before = count("s\nb", "3 characters / 2 lines", "extended")
    vm.press("left")
    expect("s\nb", before)
    edit("s\nxb", "x")
    count("s\nxb", "4 characters / 2 lines", "full")
    edit("", "right", *["backspace"] * 4)
    count("", "0 characters / 0 lines", "full")
    return {"checked": results, "edits_hid_counts": 5, "caret_kept_count": True}
