const manifest = {"name": "WorkBuddy"};
const API_VERSION = 2;
const internalAPIConnection = window.__DECKY_SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED_deckyLoaderAPIInit;
if (!internalAPIConnection) {
    throw new Error('[@decky/api]: Failed to connect to the loader as the loader API was not initialized.');
}
let api;
try {
    api = internalAPIConnection.connect(API_VERSION, manifest.name);
} catch {
    api = internalAPIConnection.connect(1, manifest.name);
}
const callable = api.callable;
const definePlugin = (fn) => (...args) => fn(...args);

const chat = callable("chat");
const getStatus = callable("get_status");
const setActiveProvider = callable("set_active_provider");
const addProvider = callable("add_provider");
const inboxInfo = callable("inbox_info");
const inboxPoll = callable("inbox_poll");
const inboxAck = callable("inbox_ack");
const chatAppend = callable("chat_append");
const chatHistory = callable("chat_history");
const inboxRecent = callable("inbox_recent");
const checkUpdate = callable("check_update");
const ghPlan = callable("gh_plan");
const ghInstall = callable("gh_install");
const getRecentFiles = callable("recent_files");
const getUpdatePref = callable("get_update_pref");
const setUpdatePref = callable("set_update_pref");
const autoUpdateRun = callable("auto_update_run");
const hostJobs = callable("host_jobs");
const hostRollback = callable("host_rollback");
const hostExec = callable("host_exec");
const takeScreenshot = callable("screenshot");
const pasteText = callable("paste_text");

const PLUGIN_TITLE = "WorkBuddy";
const UPDATE_REPO = "wann1216/workbuddy-decky";

// ===== WorkBuddy × Vela 设计语言（配色/圆角/手柄焦点与 Vela 插件一致）=====
const WB_CSS = `
.wb-btn {
  transition: transform 90ms ease, box-shadow 90ms ease, background 90ms ease, border-color 90ms ease !important;
  outline: none !important;
  overflow: hidden !important;
}
.wb-tile.gpfocus, .wb-tile:focus, .wb-tile.wb-focused {
  background: rgba(255, 255, 255, 0.24) !important;
  border-color: #ffffff !important;
  box-shadow: inset 0 0 0 1px #ffffff, 0 0 12px rgba(56, 189, 248, 0.6) !important;
  transform: translateY(-1px) !important;
}
.wb-tile.wb-active.gpfocus, .wb-tile.wb-active:focus, .wb-tile.wb-active.wb-focused {
  background: linear-gradient(135deg, #25a9ff, #0284c7) !important;
  border-color: #ffffff !important;
  box-shadow: inset 0 0 0 1px #ffffff, 0 0 14px rgba(56, 189, 248, 0.75) !important;
}
.wb-action.gpfocus, .wb-action:focus, .wb-action.wb-focused {
  background: #ffffff !important;
  color: #0b1220 !important;
  border-color: #ffffff !important;
  box-shadow: inset 0 0 0 1.5px #38bdf8, 0 2px 10px rgba(255, 255, 255, 0.3) !important;
}
.wb-btn.wb-disabled, .wb-btn.wb-disabled.gpfocus, .wb-btn.wb-disabled:focus, .wb-btn.wb-disabled.wb-focused {
  background: rgba(255, 255, 255, 0.06) !important;
  color: #64748b !important;
  opacity: 0.45 !important;
  border-color: rgba(255, 255, 255, 0.11) !important;
  box-shadow: none !important;
  transform: none !important;
}
/* 对话滚动条：掌机上用模拟鼠标拖，默认/原生太细且贴边，拖不住。
   加宽到 18px、加深轨道、拖块留足高度，同时容器右侧留出 8px 让滑动条离开面板边缘。
   注意：Steam QAM 的 BasicUI 有全局 ::-webkit-scrollbar { display: none }，
   必须用 display:block !important 才能让自定义滚动条显示出来；
   也不要加标准 scrollbar-color/scrollbar-width，Chromium 一旦设置就会忽略 ::-webkit-scrollbar 定制。 */
.wb-chat-scroll::-webkit-scrollbar {
  display: block !important;
  width: 18px !important;
  height: 18px !important;
  background: rgba(255, 255, 255, 0.08);
  border-radius: 9px;
}
.wb-chat-scroll::-webkit-scrollbar-track {
  display: block !important;
  background: rgba(255, 255, 255, 0.10);
  border-radius: 9px;
  margin: 2px 0;
}
.wb-chat-scroll::-webkit-scrollbar-thumb {
  display: block !important;
  background: rgba(203, 213, 225, 0.75);
  border-radius: 9px;
  min-height: 48px;
}
.wb-chat-scroll::-webkit-scrollbar-thumb:hover,
.wb-chat-scroll::-webkit-scrollbar-thumb:active {
  background: #38bdf8;
}
`;
const ELLIPSIS = {whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis"};
const scrollStyle = {
    maxHeight: "220px",
    overflowY: "auto",
    overflowX: "hidden",
    padding: "8px 10px",
    marginTop: "0",
    marginRight: "8px",
    boxSizing: "border-box",
    background: "rgba(255,255,255,0.045)",
    border: "1px solid rgba(255,255,255,0.09)",
    borderRadius: "9px",
    fontSize: "12px",
    lineHeight: "1.45",
    marginBottom: "6px",
    scrollPaddingTop: "18px"
};
const msgStyle = (role) => ({
    margin: "5px 0",
    padding: "6px 9px",
    borderRadius: "8px",
    boxSizing: "border-box",
    whiteSpace: "pre-wrap",
    wordBreak: "break-word",
    background: role === "user"
        ? "linear-gradient(135deg, rgba(26,159,255,0.34), rgba(14,165,233,0.16))"
        : "rgba(255,255,255,0.06)",
    border: role === "user" ? "1px solid rgba(56,189,248,0.35)" : "1px solid rgba(255,255,255,0.08)",
    color: "#e2e8f0",
    textAlign: role === "user" ? "right" : "left"
});
const tileRow = {display: "flex", gap: "8px", marginTop: "2px"};
const tile = (bg) => ({
    background: bg,
    display: "flex",
    flexDirection: "column",
    alignItems: "center",
    justifyContent: "center",
    gap: "4px",
    aspectRatio: "1 / 1"
});
const tileIcon = {fontSize: "20px", lineHeight: "1"};
const tileText = {fontSize: "11px", color: "#edf1f7", textAlign: "center", lineHeight: "1.2"};
const pillRow = {display: "flex", gap: "6px", marginTop: "6px"};
const pill = {flex: "1 1 0", padding: "7px 10px", fontSize: "12px", fontWeight: 600};
const statusLine = {
    fontSize: "12px",
    lineHeight: "16px",
    height: "16px",
    color: "#94a3b8",
    whiteSpace: "nowrap",
    overflow: "hidden",
    textOverflow: "ellipsis"
};
const msgLine = {
    fontSize: "12px",
    lineHeight: "16px",
    height: "16px",
    color: "#e05050",
    whiteSpace: "nowrap",
    overflow: "hidden",
    textOverflow: "ellipsis"
};
// 状态卡：按任务状态上色（琥珀=进行中 / 绿=完成 / 红=失败 / 灰=空闲）
const wbStatusStyle = (text, busy) => {
    const t = String(text || "");
    const bad = /失败|错误|异常|未运行|不可用/.test(t);
    const ok = /完成|已安装|已接收|成功|就绪/.test(t);
    const tone = busy ? "rgba(234,179,8,0.16)" : bad ? "rgba(224,80,80,0.18)" : ok ? "rgba(34,197,94,0.16)" : "rgba(255,255,255,0.06)";
    const bar = busy ? "#eab308" : bad ? "#e05050" : ok ? "#22c55e" : "rgba(255,255,255,0.16)";
    return Object.assign({}, statusLine, {
        height: "auto", whiteSpace: "normal", padding: "7px 10px",
        borderRadius: "10px", background: tone, borderLeft: "3px solid " + bar
    });
};
const netHint = {
    fontSize: "10.5px",
    lineHeight: "1.35",
    color: "#64748b",
    padding: "0 2px"
};
const hintStyle = {fontSize: "12px", color: "#94a3b8"};
const errStyle = {fontSize: "12px", color: "#e05050", marginBottom: "4px"};

function WbBtn({variant = "action", active = false, disabled = false, busy = false, style, onClick, children}) {
    const [focused, setFocused] = SP_REACT.useState(false);
    const isTile = variant === "tile";
    const isPrimary = variant === "primary";
    const base = isTile ? {
        minWidth: 0, width: "100%", flex: 1, margin: 0, padding: "8px 10px",
        borderRadius: 8, lineHeight: 1.25, boxSizing: "border-box", textAlign: "center",
        background: focused
            ? (active ? "linear-gradient(135deg, #25a9ff, #0284c7)" : "rgba(255,255,255,0.22)")
            : (active ? "linear-gradient(135deg, rgba(26,159,255,0.34), rgba(14,165,233,0.16))" : "rgba(255,255,255,0.06)"),
        border: focused ? "2px solid #ffffff" : (active ? "1.5px solid #38bdf8" : "1px solid rgba(255,255,255,0.11)"),
        boxShadow: focused ? "0 0 0 1px #ffffff, 0 0 14px rgba(56,189,248,0.6)" : "none",
        transform: focused ? "translateY(-1px)" : "none",
        color: "#edf1f7",
        opacity: disabled && !active ? 0.4 : busy ? 0.78 : 1
    } : {
        minWidth: 0, width: "100%", margin: 0, padding: "7px 10px",
        fontSize: 12, fontWeight: 600, borderRadius: 7, lineHeight: 1.25, boxSizing: "border-box",
        background: focused ? "#ffffff" : (isPrimary || active ? "#1a9fff" : "rgba(255,255,255,0.08)"),
        color: focused ? "#0b1220" : (isPrimary || active ? "#ffffff" : "#e2e8f0"),
        border: focused ? "1.5px solid #ffffff" : (isPrimary || active ? "1px solid #38bdf8" : "1px solid rgba(255,255,255,0.12)"),
        boxShadow: focused ? "0 0 0 2px #38bdf8, 0 2px 10px rgba(255,255,255,0.28)" : "none",
        opacity: disabled ? 0.45 : busy ? 0.78 : 1
    };
    const cls = ["wb-btn", isTile ? "wb-tile" : "wb-action", active ? "wb-active" : "",
        focused ? "wb-focused" : "", disabled ? "wb-disabled" : ""].filter(Boolean).join(" ");
    return SP_JSX.jsx(DFL.DialogButton, {
        className: cls, disabled: disabled, noFocusRing: true,
        onGamepadFocus: () => setFocused(true), onGamepadBlur: () => setFocused(false),
        onClick: () => { if (!disabled && !busy && onClick) onClick(); },
        style: Object.assign({}, base, style),
        children: children
    });
}

function WbToggleRow({label, description, checked, disabled = false, busy = false, onChange}) {
    return SP_JSX.jsxs(WbBtn, {
        variant: "tile", active: !!checked, disabled: disabled, busy: busy,
        onClick: () => onChange(!checked),
        style: {display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, padding: "8px 10px"},
        children: [
            SP_JSX.jsxs("div", {style: {flex: 1, minWidth: 0}, children: [
                SP_JSX.jsx("div", {style: Object.assign({fontSize: 12.5, fontWeight: 700, color: "#fff"}, ELLIPSIS), children: label}),
                description && SP_JSX.jsx("div", {style: Object.assign({fontSize: 11, color: checked ? "#e0f2fe" : "#94a3b8", marginTop: 2}, ELLIPSIS), children: description})
            ]}),
            SP_JSX.jsx("div", {style: {
                width: 36, height: 20, borderRadius: 10, flexShrink: 0, padding: 2, boxSizing: "border-box",
                display: "flex", alignItems: "center", justifyContent: checked ? "flex-end" : "flex-start",
                background: checked ? "#38bdf8" : "rgba(255,255,255,0.18)",
                border: checked ? "1px solid rgba(255,255,255,0.45)" : "1px solid rgba(255,255,255,0.16)"
            }, children: SP_JSX.jsx("div", {style: {width: 14, height: 14, borderRadius: "50%", background: "#ffffff", boxShadow: "0 1px 2px rgba(0,0,0,0.35)"}})})
        ]
    });
}

function WbPanel() {
    const [ghUrl, setGhUrl] = SP_REACT.useState("");
    const [ghBusy, setGhBusy] = SP_REACT.useState("");
    const [ghMsg, setGhMsg] = SP_REACT.useState("");
    const [ghData, setGhData] = SP_REACT.useState(null);
    const [messages, setMessages] = SP_REACT.useState([]);
    const [history, setHistory] = SP_REACT.useState([]);
    const [showHistory, setShowHistory] = SP_REACT.useState(false);
    const [recentFiles, setRecentFiles] = SP_REACT.useState([]);
    const [upd, setUpd] = SP_REACT.useState(null);
    const [autoUpd, setAutoUpd] = SP_REACT.useState(false);
    const [pinned, setPinned] = SP_REACT.useState(null);
    const [input, setInput] = SP_REACT.useState("");
    const [busy, setBusy] = SP_REACT.useState(false);
    const [err, setErr] = SP_REACT.useState(null);
    const [status, setStatus] = SP_REACT.useState(null);
    const [showAdd, setShowAdd] = SP_REACT.useState(false);
    const [cfgBusy, setCfgBusy] = SP_REACT.useState(false);
    const [form, setForm] = SP_REACT.useState({name: "", base_url: "", model: "", api_key: ""});
    const [inbox, setInbox] = SP_REACT.useState(null);
    const [inboxErr, setInboxErr] = SP_REACT.useState(null);
    const [jobs, setJobs] = SP_REACT.useState([]);
    const [hostMsg, setHostMsg] = SP_REACT.useState("");
    const [hostBusy, setHostBusy] = SP_REACT.useState(false);
    const [shotBusy, setShotBusy] = SP_REACT.useState(false);
    const [shotMsg, setShotMsg] = SP_REACT.useState("");
    // 正在粘贴的那条消息内容（空串=空闲），用来给气泡做个「处理中」的变淡效果
    const [pasteBusy, setPasteBusy] = SP_REACT.useState("");
    const [showQr, setShowQr] = SP_REACT.useState(false);
    const [showTiles, setShowTiles] = SP_REACT.useState(false);
    const scrollRef = SP_REACT.useRef(null);
    // 手机那条链路要跨回调读最新状态，用 ref 避免闭包拿到旧值
    const messagesRef = SP_REACT.useRef([]);
    const busyRef = SP_REACT.useRef(false);
    const pendingRef = SP_REACT.useRef(null);
    // 二维码展开时说明用户正在手机上输入，轮询要快；收起时保持低频省资源
    const showQrRef = SP_REACT.useRef(false);
    showQrRef.current = showQr;

    const patchForm = (field) => (e) => setForm(Object.assign({}, form, {[field]: e.target.value}));

    // 下拉框：把后端配置里的所有提供方都列出来（以后加新 API 不用改代码）。
    // 万一这个 Decky 版本没导出 DFL.Dropdown，退回成一排按钮，功能不受影响。
    const hasDropdown = Boolean(DFL.Dropdown);
    const hasToggle = Boolean(DFL.ToggleField);
    const providerOptions = ((status && status.providers) || []).map((p) => ({
        data: p.id,
        label: p.name + (p.model ? " · " + p.model : "") + (p.configured ? "" : "（未配置 key）")
    }));

    const switchTo = async (id) => {
        if (!id || cfgBusy || (status && status.provider_id === id)) return;
        setCfgBusy(true);
        setErr(null);
        try {
            const res = await setActiveProvider(id);
            if (res && res.ok) setStatus(res.status);
            else setErr((res && res.error) || "切换失败");
        } catch (e) {
            setErr(String(e));
        } finally {
            setCfgBusy(false);
        }
    };

    const submitProvider = async () => {
        if (cfgBusy) return;
        setCfgBusy(true);
        setErr(null);
        try {
            const res = await addProvider(form.name, form.base_url, form.model, form.api_key);
            if (res && res.ok) {
                setStatus(res.status);
                setForm({name: "", base_url: "", model: "", api_key: ""});
                setShowAdd(false);
            } else {
                setErr((res && res.error) || "添加失败");
            }
        } catch (e) {
            setErr(String(e));
        } finally {
            setCfgBusy(false);
        }
    };

    // 自动更新：开关一开就立刻检查一次，之后每次打开面板都会自动跑
    const runAutoUpdate = async (busyText) => {
        setUpd({busy: true, current: (upd && upd.current) || ""});
        try { setUpd(await autoUpdateRun()); }
        catch (e) { setUpd({ok: false, error: String(e)}); }
    };

    const toggleAutoUpdate = async (next) => {
        const on = !!next;
        setAutoUpd(on);
        try {
            const res = await setUpdatePref(on);
            if (res && res.ok === false) setErr(res.error || "开关保存失败");
        } catch (e) {
            setErr(String(e));
        }
        if (!on) { setUpd(null); return; }
        await runAutoUpdate();
    };

    SP_REACT.useEffect(() => {
        getStatus().then((s) => {
            setStatus(s);
            // 一个 API 都没有（fresh install）→ 直接把「添加 API」表单摊开，
            // 不然用户看到空面板不知道怎么开始
            if (!(s && s.providers && s.providers.length)) setShowAdd(true);
        }).catch(() => {});
    }, []);

    // 最近收到的文件：对话里「这个文件」默认就指向它，面板上也让用户看得见
    SP_REACT.useEffect(() => {
        const pull = () => getRecentFiles(8)
            .then((r) => setPinned((r && r.pinned) || null))
            .catch(() => {});
        void pull();
        const t = setInterval(() => { if (!document.hidden) void pull(); }, 20000);
        return () => clearInterval(t);
    }, []);

    SP_REACT.useEffect(() => {
        getUpdatePref().then(async (p) => {
            const on = Boolean(p && p.auto);
            setAutoUpd(on);
            if (!on) return;
            setUpd({busy: true, current: (p && p.current) || ""});
            try { setUpd(await autoUpdateRun()); }
            catch (e) { setUpd({ok: false, error: String(e)}); }
        }).catch(() => {});
    }, []);

    SP_REACT.useEffect(() => {
        const el = scrollRef.current;
        if (el) el.scrollTop = el.scrollHeight;
    }, [messages, busy]);

    SP_REACT.useEffect(() => {
        messagesRef.current = messages;
    }, [messages]);

    // 统一的发送入口：键盘输入和手机发来的消息都走这里
    const sendText = async (raw) => {
        const text = String(raw || "").trim();
        if (!text || busyRef.current) return false;
        busyRef.current = true;
        setBusy(true);
        setErr(null);
        const next = messagesRef.current.concat([{role: "user", content: text}]);
        void chatAppend("user", text);
        setHistory((h) => h.concat([{role: "user", content: text}]));
        setMessages(next);
        try {
            // 对话里发 GitHub 链接 → 直接分析并安装（不走大模型）
            const ghm = text.match(/https?:\/\/(?:www\.)?github\.com\/[\w.-]+\/[\w.-]+/i);
            if (ghm) {
                const url = ghm[0];
                const say = (str) => {
                    setMessages((ms) => ms.concat([{ role: "assistant", content: str }]));
                    void chatAppend("assistant", str);
                    setHistory((h) => h.concat([{ role: "assistant", content: str }]));
                };
                try {
                    const plan = await ghPlan(url);
                    if (!plan || !plan.ok) {
                        say("❌ 分析失败：" + ((plan && plan.error) || "未知错误"));
                        return true;
                    }
                    const rel = (plan.releases || [])[0];
                    const zip = (((rel && rel.assets) || []).find((a) => a.kind === "zip"));
                    if (!zip) {
                        const kinds = ((rel && rel.assets) || []).map((a) => a.name + "（" + a.why + "）").join("、") || "没有 asset";
                        say("这个 release 没有可安装的 zip：" + kinds);
                        return true;
                    }
                    say("正在安装 " + plan.repo + " " + rel.tag + "（" + zip.name + "）…");
                    const r = await ghInstall(url, rel.tag, zip.name);
                    say(r && r.ok
                        ? ("✅ 已安装 " + (r.name || r.id) + " v" + (r.version || "?")
                           + (r.backup ? "，旧版已备份" : "")
                           + (r.restarting ? " · 2 秒后重启 Decky 生效" : ""))
                        : ("❌ 安装失败：" + ((r && r.error) || "未知错误")));
                } catch (e) {
                    say("❌ 安装失败：" + String(e));
                }
                return true;
            }
            const res = await chat(next);
            if (res && res.ok) {
                setMessages(next.concat([{role: "assistant", content: res.content}]));
                void chatAppend("assistant", res.content);
                setHistory((h) => h.concat([{role: "assistant", content: res.content}]));
            } else {
                setErr((res && res.error) || "未知错误");
            }
            return true;
        } catch (e) {
            setErr(String(e));
            return false;
        } finally {
            busyRef.current = false;
            setBusy(false);
        }
    };

    const send = async () => {
        const text = input.trim();
        if (!text) return;
        setInput("");
        await sendText(text);
    };

    // ---- 手机输入：二维码 + 2 秒轮询 + 自动带入对话 ----
    SP_REACT.useEffect(() => {
        let stop = false;

        const loadInfo = async () => {
            try {
                const r = await inboxInfo();
                if (stop) return;
                if (r && r.ok) {
                    setInbox(r);
                    setInboxErr(null);
                } else {
                    setInboxErr((r && r.error) || "收件箱服务未运行");
                }
            } catch (e) {
                if (!stop) setInboxErr(String(e));
            }
        };

        const pollInbox = async () => {
            if (document.hidden) return;
            if (pendingRef.current || busyRef.current) return;
            try {
                const r = await inboxPoll();
                if (stop || !r || !r.ok) return;
                const items = r.items || [];
                if (items.length) pendingRef.current = items[0];
            } catch (e) { /* 下一轮再试 */ }
        };

        const flushInbox = async () => {
            if (document.hidden) return;
            const item = pendingRef.current;
            if (!item || busyRef.current) return;
            pendingRef.current = null;
            const dir = item.dir || "";
            const files = (item.files || []).map((f) => (dir ? dir + "/" + f : f));
            const caption = "[手机] " + (item.text || "（只发了附件）") +
                (files.length ? "\n附件已存到掌机：\n" + files.join("\n") : "");
            const ok = await sendText(caption);
            if (ok) {
                try { await inboxAck(item.id); } catch (e) { /* 下次会重发，忽略 */ }
            } else {
                pendingRef.current = item;  // 发失败了，留到下一轮
            }
        };

        void (async () => {
            try {
                const h = await chatHistory(50);
                if (!stop && h && h.ok) setHistory((h.items || []).map((x) => ({role: x.role, content: x.text, img: x.img || ""})));
            } catch (e) { /* 没有历史就算了 */ }
        })();

        void loadInfo();
        const t1 = setInterval(loadInfo, 120000);
        let pollTimer = 0;
        let flushTimer = 0;
        const loopPoll = async () => {
            if (stop) return;
            await pollInbox();
            pollTimer = setTimeout(loopPoll, showQrRef.current ? 2000 : 30000);
        };
        const loopFlush = async () => {
            if (stop) return;
            await flushInbox();
            flushTimer = setTimeout(loopFlush, showQrRef.current ? 1000 : 10000);
        };
        void loopPoll();
        void loopFlush();
        return () => {
            stop = true;
            clearInterval(t1);
            clearTimeout(pollTimer);
            clearTimeout(flushTimer);
        };
    }, []);

    const refreshJobs = async () => {
        if (document.hidden) return;
        try {
            const r = await hostJobs();
            if (r && r.ok) { setJobs(r.jobs || []); setHostMsg(""); }
            else setHostMsg((r && r.error) || "读取任务失败");
        } catch (e) { setHostMsg(String(e)); }
    };

    const doHost = async (cmd, arg) => {
        setHostBusy(true);
        try {
            const r = await hostExec(cmd, arg || "");
            setHostMsg((r && (r.message || r.error || r.output)) || (r && r.ok ? "完成" : "失败"));
            if (cmd === "jobs" || cmd === "rollback") await refreshJobs();
        } catch (e) { setHostMsg(String(e)); }
        finally { setHostBusy(false); }
    };

    const toggleNet = async () => {
        setHostBusy(true);
        try {
            const st = await hostExec("net-status", "");
            const msg = (st && st.message) || "";
            const toDirect = msg.indexOf("rule") >= 0;
            const r = await hostExec(toDirect ? "net-direct" : "net-rule", "");
            setHostMsg((r && (r.message || r.error)) || "已切换");
        } catch (e) { setHostMsg(String(e)); }
        finally { setHostBusy(false); }
    };

    const doRollback = async (id) => {
        setHostBusy(true);
        try {
            const r = await hostRollback(id);
            setHostMsg((r && (r.message || r.error)) || "已回滚");
            await refreshJobs();
        } catch (e) { setHostMsg(String(e)); }
        finally { setHostBusy(false); }
    };

    // ---- 截图 ----
    // 顺序很重要：先收起 QAM 再抓帧。QAM 是 Steam UI 的一部分，
    // 会和游戏一起被合成，不收起就会把面板本身拍进图里。
    const nav = (function () {
        try { return (window.SteamClient && window.SteamClient.Navigation) || null; }
        catch (e) { return null; }
    })();

    const toast = (msg) => {
        try { api.toaster.toast({title: PLUGIN_TITLE, body: msg}); } catch (e) { /* 忽略 */ }
    };

    const doShot = async () => {
        if (shotBusy) return;
        setShotBusy(true);
        setShotMsg("");
        setErr(null);
        let closed = false;
        try {
            if (nav && nav.CloseSideMenus) { nav.CloseSideMenus(); closed = true; }
        } catch (e) { closed = false; }
        // 等收起动画走完（QAM 约 300ms），否则截到半透明状态的面板
        if (closed) await new Promise((r) => setTimeout(r, 900));
        let res = null;
        try { res = await takeScreenshot(); }
        catch (e) { res = {ok: false, error: String(e)}; }
        if (closed) {
            // 先试「不带参数」，让 Steam 回到上次那个页签（也就是本插件）；
            // 不行再退到指定页签，至少保证面板能被重新打开。
            try {
                if (nav && nav.OpenQuickAccessMenu) {
                    try { nav.OpenQuickAccessMenu(); }
                    catch (e) { nav.OpenQuickAccessMenu(1); }
                }
            } catch (e) { /* 打不开就按 STEAM 键 */ }
        }
        setShotBusy(false);
        if (res && res.ok) {
            const item = {role: "user", content: res.text || "📷 截图", img: res.img || ""};
            setMessages((m) => m.concat([item]));
            setHistory((h) => h.concat([item]));
            setShotMsg("已存 " + (res.path || ""));
            toast("截图已保存");
        } else {
            const msg = (res && res.error) || "截图失败";
            setErr(msg);
            toast("截图失败：" + msg);
        }
    };

    // ---- 点气泡直接粘贴 ----
    // 顺序和截图正好相反：截图要「先收面板、截完再打开」，
    // 粘贴是「先收面板、再按键」，之后**不打开**——文字已经落进对方输入框，
    // 面板再弹出来反而挡着用户继续打字。
    const doPaste = async (m) => {
        const text = String((m && m.content) || "").trim();
        if (!text || pasteBusy) return;
        setPasteBusy(text);
        setErr(null);
        let closed = false;
        try {
            if (nav && nav.CloseSideMenus) { nav.CloseSideMenus(); closed = true; }
        } catch (e) { closed = false; }
        // 等面板收干净，把键盘焦点还给游戏/输入框
        if (closed) await new Promise((r) => setTimeout(r, 800));
        let res = null;
        try { res = await pasteText(text); }
        catch (e) { res = {ok: false, error: String(e)}; }
        setPasteBusy("");
        if (res && res.ok) {
            toast("已粘贴");
        } else {
            const msg = (res && res.error) || "粘贴失败";
            setErr(msg);
            toast("粘贴失败：" + msg);
            if (closed) {
                try { if (nav && nav.OpenQuickAccessMenu) nav.OpenQuickAccessMenu(); }
                catch (e) { /* 打不开就让用户按 STEAM 键 */ }
            }
        }
    };

    SP_REACT.useEffect(() => {
        void refreshJobs();
        const t = setInterval(() => { if (!document.hidden) void refreshJobs(); }, 60000);
        return () => clearInterval(t);
    }, []);

    const lastJob = jobs.length ? jobs[0] : null;
    const jobLine = lastJob
        ? (lastJob.kind + " · " + lastJob.name + " · " + lastJob.status)
        : "还没有安装过文件";

    const shownMsgs = showHistory ? history : messages.slice(-2);
    // 带图的消息（截图）：文字在上、缩略图在下；纯文字时行为和原来完全一样
    // 点一下气泡 → 收起面板 + 把这条文字粘进当前焦点输入框（游戏里的输入框也行）
    const rows = shownMsgs.map((m, i) => SP_JSX.jsxs("div", {
        style: Object.assign({}, msgStyle(m.role), {
            cursor: "pointer",
            opacity: pasteBusy && String(m.content) === pasteBusy ? 0.6 : 1
        }),
        title: "点击：收起面板并粘贴到当前输入框",
        onClick: () => void doPaste(m),
        children: [
            SP_JSX.jsx("div", {children: m.content}),
            m.img ? SP_JSX.jsx("img", {
                src: m.img,
                style: {display: "block", maxWidth: "100%", marginTop: "6px",
                        borderRadius: "6px", border: "1px solid rgba(255,255,255,0.16)"}
            }) : null
        ]
    }, i));

    const doGhPlan = async () => {
        const url = (ghUrl || "").trim();
        if (!url) return;
        setGhBusy("plan"); setGhMsg("正在读取 release…"); setGhData(null);
        try {
            const r = await ghPlan(url);
            if (!r || !r.ok) { setGhMsg("分析失败：" + ((r && r.error) || "未知错误")); return; }
            setGhData(r);
            const n = (r.releases || []).length;
            const inst = r.installed ? ("，已装 v" + (r.installed.version || "?")) : "，未安装";
            setGhMsg(r.repo + " · 最近 " + n + " 个 release" + inst + (r.update ? (" · " + r.update) : ""));
        } catch (e) {
            setGhMsg("分析失败：" + String(e));
        } finally { setGhBusy(""); }
    };
    const doGhInstall = async (tag, asset) => {
        setGhBusy(asset || tag); setGhMsg("正在下载并安装…");
        try {
            const r = await ghInstall(ghUrl.trim(), tag || "", asset || "");
            if (!r || !r.ok) { setGhMsg("安装失败：" + ((r && r.error) || "未知错误")); return; }
            setGhMsg("已装 " + (r.name || r.id) + " v" + (r.version || "?") + (r.backup ? "，旧版已备份" : "")
                     + (r.restarting ? "，2 秒后重启 Decky" : ""));
        } catch (e) {
            setGhMsg("安装失败：" + String(e));
        } finally { setGhBusy(""); }
    };

    const updText = (function () {
        if (!upd) return "";
        if (upd.busy) return autoUpd ? "自动更新中…" : "正在连接 GitHub…";
        if (!upd.ok) return "更新失败：" + (upd.error || "");
        const tail = upd.updated ? "（已更新，重启 Decky 生效）"
                   : upd.newer ? "（有新版）" : "（已是最新）";
        return "当前 v" + (upd.current || "?") + " · 最新 v" + (upd.latest || "?") + tail;
    })();


    return SP_JSX.jsxs(SP_JSX.Fragment, {
        children: [
            SP_JSX.jsx("style", {children: WB_CSS}),
            // 顶部留白：焦点走到标题栏（返回键）时，保证第一条内容完整露出
            SP_JSX.jsx("div", {style: {height: "6px", flexShrink: 0}}),
            SP_JSX.jsxs(DFL.PanelSection, {
                children: [
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        style: {paddingBottom: "0px", marginBottom: "-10px"},
                        children: SP_JSX.jsx(WbBtn, {
                            layout: "below",
                            onClick: async () => {
                                if (!showHistory) {
                                    try {
                                        const h = await chatHistory(50);
                                        if (h && h.ok) setHistory((h.items || []).map((x) => ({role: x.role, content: x.text, img: x.img || ""})));
                                    } catch (e) { /* 忽略 */ }
                                }
                                setShowHistory(!showHistory);
                            },
                            children: (showHistory ? "收起记录" : "对话记录") + " (" + history.length + ")"
                        })
                    }),
                ]
            }),
            SP_JSX.jsxs(DFL.PanelSection, {
                children: [
                    pinned ? SP_JSX.jsx(DFL.PanelSectionRow, {
                        style: {paddingTop: "0px", paddingBottom: "4px"},
                        children: SP_JSX.jsx("div", {
                            style: {fontSize: "11.5px", lineHeight: "1.35", color: "#94a3b8", marginBottom: "2px",
                                    whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis"},
                            children: "📎 默认文件：" + pinned.name + (pinned.count > 1 ? " 等 " + pinned.count + " 个" : "") + "（说「这个文件」就用它）"
                        })
                    }) : null,
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {className: "wb-chat-scroll", ref: scrollRef, style: scrollStyle, children: rows.length ? rows : SP_JSX.jsx("div", {style: hintStyle, children: "和 WorkBuddy 说点什么吧（回答会尽量简短）"})})
                    }),
                    rows.length ? SP_JSX.jsx(DFL.PanelSectionRow, {
                        style: {paddingTop: "0px", paddingBottom: "2px"},
                        children: SP_JSX.jsx("div", {
                            style: {fontSize: "11px", color: "#64748b", lineHeight: "1.3"},
                            children: pasteBusy
                                ? "正在粘进当前输入框…"
                                : "点任意一条气泡 → 收起面板，直接粘进当前输入框"
                        })
                    }) : null,
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(DFL.TextField, {
                            value: input,
                            placeholder: busy ? "WorkBuddy 思考中…" : "输入消息后点发送",
                            disabled: busy,
                            onChange: (e) => setInput(e.target.value)
                        })
                    }),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(WbBtn, {
                            variant: "primary",
                            layout: "below",
                            onClick: () => void send(),
                            disabled: busy || !input.trim(),
                            children: busy ? "发送中…" : "发送"
                        })
                    }),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(WbBtn, {
                            layout: "below",
                            busy: shotBusy,
                            onClick: () => void doShot(),
                            children: shotBusy ? "截图中…" : "\u{1F4F7} 截图并存入对话"
                        })
                    }),
                    shotMsg && SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {
                            style: {fontSize: "11px", color: "#94a3b8", wordBreak: "break-all"},
                            children: shotMsg
                        })
                    }),
                    err && SP_JSX.jsx(DFL.PanelSectionRow, {children: SP_JSX.jsx("div", {style: errStyle, children: "错误：" + err})})
                ]
            }),
            SP_JSX.jsxs(DFL.PanelSection, {
                title: "手机输入",
                children: [
                    showQr && inbox && inbox.qr && SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {
                            style: {display: "flex", justifyContent: "center", padding: "10px", borderRadius: "12px", background: "rgba(168,85,247,0.14)", border: "1px solid rgba(168,85,247,0.30)"},
                            children: SP_JSX.jsx("img", {
                                src: inbox.qr,
                                alt: "手机输入二维码",
                                style: {
                                    width: "152px",
                                    height: "152px",
                                    imageRendering: "pixelated",
                                    background: "#fff",
                                    padding: "6px",
                                    borderRadius: "8px"
                                }
                            })
                        })
                    }),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {
                            style: hintStyle,
                            children: inbox && inbox.url
                                ? "手机扫码 → 打字或传附件 → 发出去，内容会自动出现在下面这段对话里（附件存到掌机 ~/WorkBuddy-inbox/）"
                                : (inboxErr || "收件箱服务未运行（wb-inbox）")
                        })
                    }),
                    inbox && inbox.url && SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {
                            style: {fontSize: "11px", color: "rgba(255,255,255,0.4)", wordBreak: "break-all"},
                            children: inbox.url
                        })
                    }),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(WbBtn, {
                            layout: "below",
                            onClick: () => setShowQr(!showQr),
                            children: showQr ? "隐藏二维码" : "显示二维码"
                        })
                    })
                ]
            }),
            SP_JSX.jsxs(DFL.PanelSection, {
                title: "主机",
                children: [
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {style: wbStatusStyle(jobLine, hostBusy), children: jobLine})
                    }),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {style: msgLine, children: hostMsg || "\u00a0"})
                    }),
                    recentFiles.length ? SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {
                            style: {fontSize: "12px", lineHeight: "1.5", background: "rgba(0,0,0,0.35)",
                                    borderRadius: "6px", padding: "6px 8px", maxHeight: "120px", overflowY: "auto"},
                            children: recentFiles.map((f, i) => SP_JSX.jsx("div", {
                                children: (i + 1) + ". " + (f.name || "?")
                            }, i))
                        })
                    }) : null,
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(WbBtn, {
                            layout: "below",
                            onClick: () => setShowTiles(!showTiles),
                            children: showTiles ? "隐藏快捷操作" : "显示快捷操作"
                        })
                    }),
                    showTiles && SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsxs("div", {
                            style: tileRow,
                            children: [
                                SP_JSX.jsxs(WbBtn, {
                                    variant: "tile",
                                    busy: hostBusy,
                                    style: tile("linear-gradient(160deg, rgba(26,159,255,0.34), rgba(26,159,255,0.14))"),
                                    onClick: () => { if (!hostBusy) void doHost("jobs"); },
                                    children: [
                                        SP_JSX.jsx("div", {style: tileIcon, children: "\u21bb"}),
                                        SP_JSX.jsx("div", {style: tileText, children: "刷新状态"})
                                    ]
                                }),
                                SP_JSX.jsxs(WbBtn, {
                                    variant: "tile",
                                    busy: hostBusy,
                                    style: tile("linear-gradient(160deg, rgba(224,176,64,0.32), rgba(224,176,64,0.12))"),
                                    onClick: () => { if (!hostBusy) void doHost("clean-inbox"); },
                                    children: [
                                        SP_JSX.jsx("div", {style: tileIcon, children: "\u2715"}),
                                        SP_JSX.jsx("div", {style: tileText, children: "清理收件"})
                                    ]
                                }),
                                SP_JSX.jsxs(WbBtn, {
                                    variant: "tile",
                                    busy: hostBusy,
                                    style: tile("linear-gradient(160deg, rgba(80,192,96,0.32), rgba(80,192,96,0.12))"),
                                    onClick: () => { void (async () => {
                                        try {
                                            const r = await inboxRecent(5);
                                            if (r && r.ok) setRecentFiles(r.items || []);
                                        } catch (e) { /* 忽略 */ }
                                    })(); },
                                    children: [
                                        SP_JSX.jsx("div", {style: tileIcon, children: "\u2913"}),
                                        SP_JSX.jsx("div", {style: tileText, children: "接收文件"})
                                    ]
                                })
                            ]
                        })
                    }),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsxs("div", {
                            style: pillRow,
                            children: [
                                SP_JSX.jsx(WbBtn, {
                                    style: pill,
                                    busy: hostBusy,
                                    disabled: !(lastJob && lastJob.backup),
                                    onClick: () => { if (!hostBusy && lastJob) void doRollback(lastJob.id); },
                                    children: (lastJob && lastJob.backup) ? "回滚上一版" : "回滚上一版（无可回滚）"
                                }),
                                SP_JSX.jsx(WbBtn, {
                                    style: pill,
                                    busy: hostBusy,
                                    onClick: () => { if (!hostBusy) void toggleNet(); },
                                    children: "网络"
                                })
                            ]
                        })
                    }),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {
                            style: netHint,
                            children: "网络：点一下会切换到「其他」通道。平时用「对话」，装包、拉源码、联网失败时切到「其他」。"
                        })
                    })
                ]
            }),
            SP_JSX.jsxs(DFL.PanelSection, {
                title: "状态",
                children: [
                    hasDropdown && providerOptions.length > 0 && SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(DFL.Dropdown, {
                            rgOptions: providerOptions,
                            selectedOption: status ? status.provider_id : undefined,
                            onChange: (option) => void switchTo(String(option.data))
                        })
                    }),
                    !hasDropdown && providerOptions.map((opt) => SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(WbBtn, {
                            layout: "below",
                            active: !!(status && status.provider_id === opt.data),
                            busy: cfgBusy,
                            onClick: () => void switchTo(String(opt.data)),
                            disabled: cfgBusy || (status && status.provider_id === opt.data),
                            children: (status && status.provider_id === opt.data ? "当前：" : "切到：") + opt.label
                        })
                    }, String(opt.data))),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {style: hintStyle, children:
                            !status ? "读取中…" :
                            providerOptions.length === 0
                                ? "还没有 API 服务 · 在下面「API 管理」加一个才能对话"
                                : (status.provider_name || "—") + " · 模型：" + (status.model || "未知")
                                  + (status.configured ? " · key ****" + status.key_tail : " · 未配置 key")})
                    }),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(WbBtn, {
                            layout: "below",
                            onClick: () => { setMessages([]); setErr(null); },
                            disabled: busy || !messages.length,
                            children: "清空对话"
                        })
                    })
                ]
            }),
            SP_JSX.jsxs(DFL.PanelSection, {
                title: "API 管理",
                children: [
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(WbBtn, {
                            layout: "below",
                            onClick: () => setShowAdd(!showAdd),
                            children: showAdd ? "取消" : "＋ 添加 API"
                        })
                    }),
                    showAdd && SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(DFL.TextField, {
                            label: "名称",
                            value: form.name,
                            placeholder: "随便写，例如 豆包 / 本地 Ollama",
                            onChange: patchForm("name")
                        })
                    }),
                    showAdd && SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(DFL.TextField, {
                            label: "接口地址",
                            value: form.base_url,
                            placeholder: "https://ark.cn-beijing.volces.com/api/v3",
                            onChange: patchForm("base_url")
                        })
                    }),
                    showAdd && SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(DFL.TextField, {
                            label: "模型",
                            value: form.model,
                            placeholder: "doubao-seed-2-1-lite-260915",
                            onChange: patchForm("model")
                        })
                    }),
                    showAdd && SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(DFL.TextField, {
                            label: "API Key",
                            value: form.api_key,
                            placeholder: "sk-...",
                            onChange: patchForm("api_key")
                        })
                    }),
                    showAdd && SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(WbBtn, {
                            layout: "below",
                            onClick: () => void submitProvider(),
                            disabled: cfgBusy || !form.name.trim() || !form.base_url.trim() || !form.model.trim(),
                            children: cfgBusy ? "保存中…" : "保存并加入下拉框"
                        })
                    })
                ]
            }),
            SP_JSX.jsxs(DFL.PanelSection, {
                children: [
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(WbToggleRow, {
                            label: "自动更新",
                            description: "指向 " + UPDATE_REPO + " · 开了以后每次打开面板自动检查",
                            checked: autoUpd,
                            onChange: (v) => void toggleAutoUpdate(!!v)
                        })
                    }),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {style: hintStyle, children:
                            "更新至 GitHub · " + UPDATE_REPO + " 的最新正式版"})
                    }),
                    upd ? SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {style: upd.ok ? hintStyle : msgLine, children: updText})
                    }) : null
                ]
            })
        ]
    });
}

var index = definePlugin(() => ({
    name: PLUGIN_TITLE,
    titleView: SP_JSX.jsx("div", {className: DFL.staticClasses.Title, children: PLUGIN_TITLE}),
    // 图标：纯文本 "AI"（不经自定义组件 / svg / 图片，尽量排除渲染链路问题）
    icon: SP_JSX.jsx("span", {
        style: {
            display: "inline-block",
            fontSize: "15px",
            fontWeight: 800,
            letterSpacing: "0.5px",
            lineHeight: "1",
            color: "inherit"
        },
        children: "AI"
    }),
    content: SP_JSX.jsx(WbPanel, {}),
    onDismount() {}
}));

export { index as default };
