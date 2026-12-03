import XCTest

@testable import PCKit

final class TerminalCommandsTests: XCTestCase {
    struct Fake: ProcessSource {
        var procs: [ProcInfo]
        var args: [pid_t: (String?, [String])] = [:]
        var input: [dev_t: Date] = [:]
        func processes() -> [ProcInfo] { procs }
        func arguments(pid: pid_t) -> (executable: String?, argv: [String])? { args[pid].map { ($0.0, $0.1) } }
        func lastInput(tty: dev_t) -> Date? { input[tty] }
    }

    let watched = [
        WatchedProcess(name: "claude", label: "Claude Code"), WatchedProcess(name: "codex", label: "Codex"),
        WatchedProcess(name: "opencode", label: "OpenCode"),
    ]

    func testNames() {
        // Native Claude Code: the executable is a version file, argv[0] is the command.
        XCTAssertTrue(
            TerminalCommands.names(executable: "/Users/k/.local/share/claude/versions/2.1.3", argv: ["claude"])
                .contains("claude"))
        // npm install: `node /opt/homebrew/bin/claude`.
        XCTAssertTrue(
            TerminalCommands.names(
                executable: "/opt/homebrew/bin/node", argv: ["node", "--no-warnings", "/opt/homebrew/bin/claude"]
            ).contains("claude"))
        XCTAssertTrue(
            TerminalCommands.names(executable: "/usr/bin/python3", argv: ["python3", "/x/aider.py"]).contains("aider"))
        XCTAssertTrue(TerminalCommands.names(executable: "/bin/zsh", argv: ["-zsh"]).contains("zsh"))
        XCTAssertFalse(TerminalCommands.names(executable: "/bin/zsh", argv: ["zsh", "claude"]).contains("claude"))
    }

    func testDetectsDescendantOfTerminal() {
        var f = Fake(procs: [
            ProcInfo(pid: 100, ppid: 1, comm: "Terminal"),
            ProcInfo(pid: 101, ppid: 100, comm: "login", tty: 6),
            ProcInfo(pid: 102, ppid: 101, comm: "zsh", tty: 6),
            ProcInfo(pid: 103, ppid: 102, comm: "2.1.3", tty: 6),
            ProcInfo(pid: 200, ppid: 1, comm: "codex"),  // not under the terminal
        ])
        f.args = [
            101: ("/usr/bin/login", ["login"]), 102: ("/bin/zsh", ["-zsh"]),
            103: ("/Users/k/.local/share/claude/versions/2.1.3", ["claude"]),
            200: ("/opt/homebrew/bin/codex", ["codex"]),
        ]
        XCTAssertEqual(TerminalCommands.detect(appPID: 100, watched: watched, source: f)?.label, "Claude Code")
        XCTAssertNil(TerminalCommands.detect(appPID: 100, watched: [], source: f))
        f.procs[3].running = false  // Ctrl-Z
        XCTAssertNil(TerminalCommands.detect(appPID: 100, watched: watched, source: f))
    }

    func testLatestInputWins() {
        var f = Fake(procs: [
            ProcInfo(pid: 10, ppid: 1, comm: "ghostty"),
            ProcInfo(pid: 11, ppid: 10, comm: "zsh", tty: 1),
            ProcInfo(pid: 12, ppid: 11, comm: "claude", tty: 1),
            ProcInfo(pid: 21, ppid: 10, comm: "zsh", tty: 2),
            ProcInfo(pid: 22, ppid: 21, comm: "codex", tty: 2),
        ])
        f.args = [12: ("/x/claude", ["claude"]), 22: ("/x/codex", ["codex"])]
        f.input = [1: Date(timeIntervalSince1970: 100), 2: Date(timeIntervalSince1970: 200)]
        XCTAssertEqual(TerminalCommands.detect(appPID: 10, watched: watched, source: f)?.name, "codex")
        f.input[1] = Date(timeIntervalSince1970: 300)
        XCTAssertEqual(TerminalCommands.detect(appPID: 10, watched: watched, source: f)?.name, "claude")
    }

    func testITermServerAfterRestart() {
        var f = Fake(procs: [
            ProcInfo(pid: 50, ppid: 1, comm: "iTerm2"),
            ProcInfo(pid: 40, ppid: 1, comm: "iTermServer-3.7"),
            ProcInfo(pid: 41, ppid: 40, comm: "login", tty: 3),
            ProcInfo(pid: 42, ppid: 41, comm: "opencode", tty: 3),
        ])
        f.args = [42: ("/opt/homebrew/bin/opencode", ["opencode"])]
        XCTAssertEqual(TerminalCommands.detect(appPID: 50, watched: watched, source: f)?.name, "opencode")
    }

    func testProcArgsParsing() {
        var b: [UInt8] = []
        withUnsafeBytes(of: Int32(2)) { b += $0 }
        b += Array("/bin/node".utf8) + [0, 0, 0] + Array("node".utf8) + [0] + Array("/x/claude".utf8) + [0]
        b += Array("HOME=/x".utf8) + [0]
        let r = SystemProcessSource.parseProcArgs(b)
        XCTAssertEqual(r?.executable, "/bin/node")
        XCTAssertEqual(r?.argv, ["node", "/x/claude"])
    }

    /// The real process table: this test process is found under its parent.
    func testSystemSource() {
        let src = SystemProcessSource()
        let me = getpid()
        let procs = src.processes()
        XCTAssertTrue(procs.contains { $0.pid == me && $0.ppid == getppid() })
        XCTAssertNotNil(src.arguments(pid: me)?.executable)
    }
}
