import Darwin
import Foundation

/// Watched command-line tools that run in the frontmost terminal app (device protocol > Terminal commands).
public enum TerminalCommands {
    /// Terminal apps. Other apps (ChatGPT, T3 Code, Claude) run these tools as children all the time.
    public static let terminalBundleIDs: Set<String> = [
        "com.apple.Terminal", "com.googlecode.iterm2", "com.mitchellh.ghostty", "dev.warp.Warp-Stable",
        "dev.warp.Warp", "dev.warp.Warp-Preview", "com.github.wez.wezterm", "net.kovidgoyal.kitty", "org.alacritty",
        "co.zeit.hyper", "org.tabby", "com.raphaelamorim.rio",
    ]

    static let interpreters: Set<String> = ["node", "bun", "deno", "ruby", "perl"]
    static let scriptExtensions = [".js", ".mjs", ".cjs", ".ts", ".py"]

    public static func isTerminal(_ bundleID: String) -> Bool { terminalBundleIDs.contains(bundleID) }

    /// Names a process can have: basenames of its executable, `argv[0]` and, for an interpreter, the script.
    static func names(executable: String?, argv: [String]) -> Set<String> {
        func base(_ s: String) -> String { (s as NSString).lastPathComponent.lowercased() }
        var out: Set<String> = []
        if let executable, !executable.isEmpty { out.insert(base(executable)) }
        if let a0 = argv.first, !a0.isEmpty { out.insert(base(a0).trimmingCharacters(in: ["-"])) }
        let interpreter = [executable, argv.first].compactMap { $0.map(base) }.contains {
            interpreters.contains($0) || $0.hasPrefix("python")
        }
        if interpreter, let script = argv.dropFirst().first(where: { !$0.hasPrefix("-") }) {
            var s = base(script)
            for ext in scriptExtensions where s.hasSuffix(ext) { s.removeLast(ext.count) }
            out.insert(s)
        }
        return out
    }

    /// The watched command that runs under the terminal app `appPID`, or nil.
    /// Any tab counts; with several commands, the one on the tty with the latest input wins.
    public static func detect(appPID: pid_t, watched: [WatchedProcess], source: some ProcessSource)
        -> WatchedProcess?
    {
        guard !watched.isEmpty else { return nil }
        let byName = Dictionary(watched.map { ($0.name.lowercased(), $0) }, uniquingKeysWith: { a, _ in a })
        let procs = source.processes()
        var children: [pid_t: [ProcInfo]] = [:]
        for p in procs { children[p.ppid, default: []].append(p) }
        // iTerm2 runs sessions under `iTermServer` processes, which outlive an iTerm2 restart (parent launchd).
        var roots = [appPID]
        if procs.contains(where: { $0.pid == appPID && $0.comm.hasPrefix("iTerm2") }) {
            roots += procs.filter { $0.comm.hasPrefix("iTermServer") && $0.ppid == 1 }.map(\.pid)
        }
        var found: [(WatchedProcess, Date)] = []
        var queue = roots.flatMap { children[$0] ?? [] }
        var seen = Set(roots)
        while let p = queue.popLast() {
            guard seen.insert(p.pid).inserted else { continue }
            queue += children[p.pid] ?? []
            guard p.running, let args = source.arguments(pid: p.pid) else { continue }
            let names = names(executable: args.executable, argv: args.argv)
            guard let w = names.lazy.compactMap({ byName[$0] }).first else { continue }
            found.append((w, p.tty.flatMap { source.lastInput(tty: $0) } ?? .distantPast))
        }
        return found.max { $0.1 < $1.1 }?.0
    }
}

public struct ProcInfo: Sendable, Equatable {
    public var pid: pid_t
    public var ppid: pid_t
    /// `p_comm`: executable name, max 16 chars.
    public var comm: String
    /// Not stopped (`Ctrl-Z`) and not a zombie.
    public var running: Bool
    /// Controlling terminal device, if any.
    public var tty: dev_t?

    public init(pid: pid_t, ppid: pid_t, comm: String, running: Bool = true, tty: dev_t? = nil) {
        self.pid = pid
        self.ppid = ppid
        self.comm = comm
        self.running = running
        self.tty = tty
    }
}

public protocol ProcessSource {
    /// All processes (the tree goes through `login`, which runs as root).
    func processes() -> [ProcInfo]
    /// Executable path and argv, or nil when not readable.
    func arguments(pid: pid_t) -> (executable: String?, argv: [String])?
    /// Last input time on a terminal device (its access time, as `w` reads it).
    func lastInput(tty: dev_t) -> Date?
}

#if os(macOS)
    /// Reads the process table with `sysctl` (no permission needed for the current user's processes).
    public struct SystemProcessSource: ProcessSource {
        public init() {}

        public func processes() -> [ProcInfo] {
            // All users: terminal sessions run under `login` (root), so a per-user list breaks the tree.
            var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0]
            var size = 0
            guard sysctl(&mib, 3, nil, &size, nil, 0) == 0, size > 0 else { return [] }
            size += size / 8  // processes started between the two calls
            var buf = [kinfo_proc](repeating: kinfo_proc(), count: size / MemoryLayout<kinfo_proc>.stride)
            guard sysctl(&mib, 3, &buf, &size, nil, 0) == 0 else { return [] }
            let n = size / MemoryLayout<kinfo_proc>.stride
            return buf.prefix(n).map { k in
                var comm = k.kp_proc.p_comm
                let name = withUnsafeBytes(of: &comm) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
                let stat = Int32(k.kp_proc.p_stat)
                let tdev = k.kp_eproc.e_tdev
                // `SSTOP` (4) and `SZOMB` (5) from <sys/proc.h>; `NODEV` is -1.
                return ProcInfo(
                    pid: k.kp_proc.p_pid, ppid: k.kp_eproc.e_ppid, comm: name, running: stat != 4 && stat != 5,
                    tty: tdev == -1 ? nil : tdev)
            }
        }

        public func arguments(pid: pid_t) -> (executable: String?, argv: [String])? {
            var mib: [Int32] = [CTL_KERN, KERN_PROCARGS2, pid]
            var size = 0
            guard sysctl(&mib, 3, nil, &size, nil, 0) == 0, size > MemoryLayout<Int32>.size else { return nil }
            var buf = [UInt8](repeating: 0, count: size)
            guard sysctl(&mib, 3, &buf, &size, nil, 0) == 0 else { return nil }
            return Self.parseProcArgs(Array(buf.prefix(size)))
        }

        /// `KERN_PROCARGS2` layout: argc (Int32), executable path, NUL padding, then argc NUL-terminated strings.
        static func parseProcArgs(_ buf: [UInt8]) -> (executable: String?, argv: [String])? {
            guard buf.count > 4 else { return nil }
            let argc = Int(buf.withUnsafeBytes { $0.loadUnaligned(as: Int32.self) })
            var i = 4
            func string() -> String {
                let start = i
                while i < buf.count, buf[i] != 0 { i += 1 }
                return String(decoding: buf[start..<i], as: UTF8.self)
            }
            let exe = string()
            while i < buf.count, buf[i] == 0 { i += 1 }
            var argv: [String] = []
            while argv.count < min(argc, 4), i < buf.count {
                argv.append(string())
                i += 1
            }
            return (exe.isEmpty ? nil : exe, argv)
        }

        public func lastInput(tty: dev_t) -> Date? {
            guard let name = devname(tty, S_IFCHR) else { return nil }
            var st = stat()
            guard stat("/dev/" + String(cString: name), &st) == 0 else { return nil }
            return Date(timeIntervalSince1970: TimeInterval(st.st_atimespec.tv_sec))
        }
    }
#endif
