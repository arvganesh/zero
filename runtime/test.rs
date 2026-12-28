#[path = "../src/bin/room_runtime.rs"]
mod runtime;

use std::process::Command;

#[test]
#[ignore = "requires host LuaJIT and luac5.1"]
fn parity_with_koreader_script() {
    assert!(
        Command::new("python3")
            .args(["runtime/compile.py", "--check"])
            .status()
            .unwrap()
            .success()
    );
    let result = Command::new("luajit")
        .args([
            "-e",
            r#"
            local chapter = assert(loadfile("runtime/chapter.lua"))
            for total=1,32 do
                for page=0,total+1 do
                    for next_start=0,total+1 do
                        print(chapter(page, next_start, total))
                    end
                end
            end
        "#,
        ])
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    let output = String::from_utf8(result.stdout).unwrap();
    let mut results = output.lines();
    for total in 1..=32 {
        for page in 0..=total + 1 {
            for next in 0..=total + 1 {
                let expected = results.next().unwrap().parse::<i32>().unwrap();
                assert_eq!(
                    runtime::chapter(page, next, total),
                    expected,
                    "{page} {next} {total}"
                );
            }
        }
    }
    assert_eq!(results.next(), None);
}
