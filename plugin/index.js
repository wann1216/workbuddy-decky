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
const getRecentFiles = callable("recent_files");
const getUpdatePref = callable("get_update_pref");
const setUpdatePref = callable("set_update_pref");
const autoUpdateRun = callable("auto_update_run");
const hostJobs = callable("host_jobs");
const hostRollback = callable("host_rollback");
const hostExec = callable("host_exec");

const PLUGIN_TITLE = "WorkBuddy";
const UPDATE_REPO = "wann1216/workbuddy-decky";

const scrollStyle = {
    maxHeight: "220px",
    overflowY: "auto",
    overflowX: "hidden",
    padding: "6px",
    marginTop: "-6px",
    background: "rgba(0, 0, 0, 0.35)",
    borderRadius: "6px",
    fontSize: "13px",
    lineHeight: "1.45",
    marginBottom: "6px",
    scrollPaddingTop: "18px"
};
const msgStyle = (role) => ({
    margin: "4px 0",
    padding: "5px 8px",
    borderRadius: "6px",
    whiteSpace: "pre-wrap",
    wordBreak: "break-word",
    background: role === "user" ? "rgba(41, 128, 255, 0.25)" : "rgba(255, 255, 255, 0.08)",
    color: "#e8e8e8",
    textAlign: role === "user" ? "right" : "left"
});
const tileRow = {display: "flex", gap: "8px", marginTop: "2px"};
const tile = (bg) => ({
    flex: "1 1 0",
    minWidth: "0",
    aspectRatio: "1 / 1",
    display: "flex",
    flexDirection: "column",
    alignItems: "center",
    justifyContent: "center",
    gap: "4px",
    borderRadius: "10px",
    background: bg,
    border: "1px solid rgba(255,255,255,0.10)",
    cursor: "pointer",
    userSelect: "none",
    transition: "background 140ms ease, transform 140ms ease, opacity 140ms ease"
});
const tileIcon = {fontSize: "20px", lineHeight: "1"};
const tileText = {fontSize: "11px", color: "#e8e8e8", textAlign: "center", lineHeight: "1.2"};
const pillRow = {display: "flex", gap: "6px", marginTop: "6px"};
const pill = {
    flex: "1 1 0",
    padding: "6px 0",
    textAlign: "center",
    fontSize: "11px",
    borderRadius: "14px",
    background: "rgba(255,255,255,0.08)",
    border: "1px solid rgba(255,255,255,0.08)",
    cursor: "pointer",
    userSelect: "none",
    color: "#dfe3ea",
    transition: "background 140ms ease, opacity 140ms ease"
};
const statusLine = {
    fontSize: "12px",
    lineHeight: "16px",
    height: "16px",
    color: "rgba(255,255,255,0.55)",
    whiteSpace: "nowrap",
    overflow: "hidden",
    textOverflow: "ellipsis"
};
const msgLine = {
    fontSize: "12px",
    lineHeight: "16px",
    height: "16px",
    color: "#ff7b72",
    whiteSpace: "nowrap",
    overflow: "hidden",
    textOverflow: "ellipsis"
};
const netHint = {
    fontSize: "10.5px",
    lineHeight: "1.35",
    color: "rgba(255,255,255,0.42)",
    padding: "0 2px"
};
const hintStyle = {fontSize: "12px", color: "rgba(255,255,255,0.55)"};
const errStyle = {fontSize: "12px", color: "#ff7b72", marginBottom: "4px"};

function WbPanel() {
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
                if (!stop && h && h.ok) setHistory((h.items || []).map((x) => ({role: x.role, content: x.text})));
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
    const rows = shownMsgs.map((m, i) => SP_JSX.jsx("div", {style: msgStyle(m.role), children: m.content}, i));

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
            // 顶部留白：焦点走到标题栏（返回键）时，保证第一条内容完整露出
            SP_JSX.jsx("div", {style: {height: "6px", flexShrink: 0}}),
            SP_JSX.jsxs(DFL.PanelSection, {
                children: [
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        style: {paddingBottom: "0px", marginBottom: "-10px"},
                        children: SP_JSX.jsx(DFL.ButtonItem, {
                            layout: "below",
                            onClick: async () => {
                                if (!showHistory) {
                                    try {
                                        const h = await chatHistory(50);
                                        if (h && h.ok) setHistory((h.items || []).map((x) => ({role: x.role, content: x.text})));
                                    } catch (e) { /* 忽略 */ }
                                }
                                setShowHistory(!showHistory);
                            },
                            children: (showHistory ? "收起记录" : "对话记录") + " (" + history.length + ")"
                        })
                    })
                ]
            }),
            SP_JSX.jsxs(DFL.PanelSection, {
                children: [
                    pinned ? SP_JSX.jsx(DFL.PanelSectionRow, {
                        style: {paddingBottom: "0px"},
                        children: SP_JSX.jsx("div", {
                            style: {fontSize: "11.5px", lineHeight: "1.35", color: "rgba(255,255,255,0.5)",
                                    whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis"},
                            children: "📎 默认文件：" + pinned.name + (pinned.count > 1 ? " 等 " + pinned.count + " 个" : "") + "（说「这个文件」就用它）"
                        })
                    }) : null,
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {ref: scrollRef, style: scrollStyle, children: rows.length ? rows : SP_JSX.jsx("div", {style: hintStyle, children: "和 WorkBuddy 说点什么吧（回答会尽量简短）"})})
                    }),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(DFL.TextField, {
                            value: input,
                            placeholder: busy ? "WorkBuddy 思考中…" : "输入消息后点发送",
                            disabled: busy,
                            onChange: (e) => setInput(e.target.value)
                        })
                    }),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx(DFL.ButtonItem, {
                            layout: "below",
                            onClick: () => void send(),
                            disabled: busy || !input.trim(),
                            children: busy ? "发送中…" : "发送"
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
                            style: {display: "flex", justifyContent: "center"},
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
                        children: SP_JSX.jsx(DFL.ButtonItem, {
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
                        children: SP_JSX.jsx("div", {style: statusLine, children: jobLine})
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
                        children: SP_JSX.jsx(DFL.ButtonItem, {
                            layout: "below",
                            onClick: () => setShowTiles(!showTiles),
                            children: showTiles ? "隐藏快捷操作" : "显示快捷操作"
                        })
                    }),
                    showTiles && SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsxs("div", {
                            style: tileRow,
                            children: [
                                SP_JSX.jsxs("div", {
                                    style: tile("linear-gradient(160deg, rgba(56,132,255,0.34), rgba(56,132,255,0.14))"),
                                    onClick: () => { if (!hostBusy) void doHost("jobs"); },
                                    children: [
                                        SP_JSX.jsx("div", {style: tileIcon, children: "\u21bb"}),
                                        SP_JSX.jsx("div", {style: tileText, children: "刷新状态"})
                                    ]
                                }),
                                SP_JSX.jsxs("div", {
                                    style: tile("linear-gradient(160deg, rgba(255,169,64,0.32), rgba(255,169,64,0.12))"),
                                    onClick: () => { if (!hostBusy) void doHost("clean-inbox"); },
                                    children: [
                                        SP_JSX.jsx("div", {style: tileIcon, children: "\u2715"}),
                                        SP_JSX.jsx("div", {style: tileText, children: "清理收件"})
                                    ]
                                }),
                                SP_JSX.jsxs("div", {
                                    style: tile("linear-gradient(160deg, rgba(76,201,150,0.32), rgba(76,201,150,0.12))"),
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
                                SP_JSX.jsx("div", {
                                    style: Object.assign({}, pill, {opacity: (lastJob && lastJob.backup) ? 1 : 0.35, pointerEvents: (lastJob && lastJob.backup) ? "auto" : "none"}),
                                    onClick: () => { if (!hostBusy && lastJob) void doRollback(lastJob.id); },
                                    children: (lastJob && lastJob.backup) ? "回滚上一版" : "回滚上一版（无可回滚）"
                                }),
                                SP_JSX.jsx("div", {
                                    style: pill, onClick: () => { if (!hostBusy) void toggleNet(); },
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
                        children: SP_JSX.jsx(DFL.ButtonItem, {
                            layout: "below",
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
                        children: SP_JSX.jsx(DFL.ButtonItem, {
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
                        children: SP_JSX.jsx(DFL.ButtonItem, {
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
                        children: SP_JSX.jsx(DFL.ButtonItem, {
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
                        children: hasToggle
                            ? SP_JSX.jsx(DFL.ToggleField, {
                                label: "自动更新",
                                checked: autoUpd,
                                onChange: (v) => void toggleAutoUpdate(
                                    v && typeof v === "object" && "target" in v ? !!v.target.checked : !!v)
                            })
                            : SP_JSX.jsx(DFL.ButtonItem, {
                                layout: "below",
                                onClick: () => void toggleAutoUpdate(!autoUpd),
                                children: "自动更新：" + (autoUpd ? "开" : "关")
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
