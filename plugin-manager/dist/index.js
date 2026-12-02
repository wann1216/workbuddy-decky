const manifest = {"name": "插件管理器"};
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

const pluginsList = callable("plugins_list");
const pluginToggle = callable("plugin_toggle");
const pluginReorder = callable("plugin_reorder");

const PLUGIN_TITLE = "插件管理器";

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
.wb-plain, .wb-plain.gpfocus, .wb-plain:focus, .wb-plain.wb-focused {
  background: transparent !important;
  border: none !important;
}
.wb-plain.gpfocus, .wb-plain:focus, .wb-plain.wb-focused {
  box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.75) !important;
}
`;
const ELLIPSIS = {whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis"};
const scrollStyle = {
    maxHeight: "220px",
    overflowY: "auto",
    overflowX: "hidden",
    padding: "8px 10px",
    marginTop: "0",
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
    const isPlain = variant === "plain";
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
    } : isPlain ? {
        minWidth: 0, width: "auto", margin: 0, padding: 2,
        borderRadius: 10, lineHeight: 1, boxSizing: "border-box",
        background: "transparent", border: "none",
        boxShadow: focused ? "0 0 0 2px rgba(56,189,248,0.75)" : "none",
        transform: "none",
        color: "#edf1f7",
        opacity: disabled ? 0.45 : busy ? 0.78 : 1
    } : {
        minWidth: 0, width: "100%", margin: 0, padding: "7px 10px",
        fontSize: 12, fontWeight: 600, borderRadius: 7, lineHeight: 1.25, boxSizing: "border-box",
        background: focused ? "#ffffff" : (isPrimary || active ? "#1a9fff" : "rgba(255,255,255,0.08)"),
        color: focused ? "#0b1220" : (isPrimary || active ? "#ffffff" : "#e2e8f0"),
        border: focused ? "1.5px solid #ffffff" : (isPrimary || active ? "1px solid #38bdf8" : "1px solid rgba(255,255,255,0.12)"),
        boxShadow: focused ? "0 0 0 2px #38bdf8, 0 2px 10px rgba(255,255,255,0.28)" : "none",
        opacity: disabled ? 0.45 : busy ? 0.78 : 1
    };
    const cls = ["wb-btn", isTile ? "wb-tile" : isPlain ? "wb-plain" : "wb-action", active ? "wb-active" : "",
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

function PluginIcon({size = 13, color = "#38bdf8"}) {
    return SP_JSX.jsx("svg", {
        viewBox: "0 0 384 512", width: Math.round(size * 384 / 512), height: size,
        fill: color, style: {verticalAlign: "-2px", flexShrink: 0},
        children: SP_JSX.jsx("path", {
            transform: "translate(192 256) rotate(45) scale(0.62) translate(-192 -256)",
            d: "M320,32a32,32,0,0,0-64,0v96h64Zm48,128H16A16,16,0,0,0,0,176v32a16,16,0,0,0,16,16H32v32A160.07,160.07,0,0,0,160,412.8V512h64V412.8A160.07,160.07,0,0,0,352,256V224h16a16,16,0,0,0,16-16V176A16,16,0,0,0,368,160ZM128,32a32,32,0,0,0-64,0v96h64Z"
        })
    });
}

function PMPanel() {
    const [items, setItems] = SP_REACT.useState([]);
    const [sel, setSel] = SP_REACT.useState(null);
    const [busy, setBusy] = SP_REACT.useState(null);
    const [confirm, setConfirm] = SP_REACT.useState(null);
    const [msg, setMsg] = SP_REACT.useState("");
    const [sortMode, setSortMode] = SP_REACT.useState(false);

    const load = () => {
        setMsg("");
        return pluginsList().then((r) => {
            const its = ((r && r.ok && r.items) || [])
                .filter((x) => x.id !== "plugin-manager" && x.name !== PLUGIN_TITLE);
            setItems(its);
            setSel((cur) => (its.some((x) => x.id === cur) ? cur : (its[0] ? its[0].id : null)));
        }).catch((e) => setMsg(String(e)));
    };
    SP_REACT.useEffect(() => { void load(); }, []);

    const doToggle = async (it, enable) => {
        setConfirm(null);
        setBusy(it.id);
        try {
            const r = await pluginToggle(it.id, enable);
            if (r && r.ok) {
                setItems((xs) => xs.map((x) => (x.id === it.id ? Object.assign({}, x, {enabled: enable}) : x)));
                setMsg((enable ? "已启用 " : "已停用 ") + it.name + "，2 秒后重启插件加载器生效…");
            } else {
                setMsg((r && r.error) || "操作失败");
            }
        } catch (e) {
            setMsg(String(e));
        } finally {
            setBusy(null);
        }
    };
    const onSwitchClick = (it) => {
        setSel(it.id);
        if (it.enabled && it.important) { setConfirm(it.id); return; }
        void doToggle(it, !it.enabled);
    };
    const move = (idx, dir) => {
        setItems((xs) => {
            const j = idx + dir;
            if (j < 0 || j >= xs.length) return xs;
            const arr = xs.slice();
            const t = arr[idx]; arr[idx] = arr[j]; arr[j] = t;
            return arr;
        });
    };
    const saveOrder = async () => {
        setBusy("__order__");
        try {
            const r = await pluginReorder(items.map((x) => x.id));
            if (r && r.ok) setMsg("排序已保存，2 秒后重启插件加载器生效…");
            else setMsg((r && r.error) || "保存失败");
        } catch (e) {
            setMsg(String(e));
        } finally {
            setBusy(null);
        }
    };

    const cur = items.find((x) => x.id === sel) || items[0] || null;
    const rows = items.map((it, idx) => SP_JSX.jsxs("div", {
        style: {
            display: "flex", alignItems: "center", gap: 8,
            padding: "8px 10px", borderRadius: 9, cursor: "pointer", marginBottom: 6,
            background: (cur && cur.id === it.id) ? "rgba(26,159,255,0.16)" : "rgba(255,255,255,0.05)",
            border: (cur && cur.id === it.id) ? "1px solid rgba(56,189,248,0.65)" : "1px solid rgba(255,255,255,0.10)"
        },
        onClick: () => setSel(it.id),
        onMouseEnter: () => setSel(it.id),
        children: [
            SP_JSX.jsxs("div", {style: {flex: 1, minWidth: 0}, children: [
                SP_JSX.jsxs("div", {style: {
                    fontSize: 12.5, fontWeight: 700,
                    color: it.important ? "#ffd166" : "#ffffff",
                    whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis"
                }, children: [
                    it.name,
                    it.important ? SP_JSX.jsx("span", {style: {
                        marginLeft: 6, fontSize: 9.5, fontWeight: 700, color: "#1c1e24",
                        background: "#ffd166", borderRadius: 7, padding: "1px 6px"
                    }, children: "★ 特别重要"}) : null
                ]}),
                SP_JSX.jsx("div", {style: {
                    fontSize: 10.5, lineHeight: 1.5, color: it.enabled ? "#94a3b8" : "#64748b", marginTop: 3,
                    wordBreak: "break-word", overflow: "hidden",
                    display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical"
                }, children: it.desc || ("v" + (it.version || "?") + " · " + (it.author || "未知作者") + " · " + (it.enabled ? "已启用" : "已停用"))})
            ]}),
            sortMode
                ? SP_JSX.jsxs("div", {style: {display: "flex", gap: 6, flexShrink: 0}, children: [
                    SP_JSX.jsx(WbBtn, {disabled: idx === 0, onClick: () => move(idx, -1), children: "↑"}),
                    SP_JSX.jsx(WbBtn, {disabled: idx === items.length - 1, onClick: () => move(idx, 1), children: "↓"})
                ]})
                : confirm === it.id
                ? SP_JSX.jsxs("div", {style: {display: "flex", gap: 6, flexShrink: 0}, children: [
                    SP_JSX.jsx(WbBtn, {variant: "primary", busy: busy === it.id, onClick: () => void doToggle(it, false), children: "确认停用"}),
                    SP_JSX.jsx(WbBtn, {onClick: () => setConfirm(null), children: "取消"})
                ]})
                : SP_JSX.jsx(WbBtn, {
                    variant: "plain", active: it.enabled, busy: busy === it.id,
                    style: {flexShrink: 0},
                    onClick: () => onSwitchClick(it),
                    children: SP_JSX.jsx("div", {style: {
                        width: 36, height: 20, borderRadius: 10, padding: 2, boxSizing: "border-box",
                        display: "flex", alignItems: "center",
                        justifyContent: it.enabled ? "flex-end" : "flex-start",
                        background: it.enabled ? "#38bdf8" : "rgba(255,255,255,0.18)",
                        border: it.enabled ? "1px solid rgba(255,255,255,0.45)" : "1px solid rgba(255,255,255,0.16)"
                    }, children: SP_JSX.jsx("div", {style: {
                        width: 14, height: 14, borderRadius: "50%", background: "#ffffff",
                        boxShadow: "0 1px 2px rgba(0,0,0,0.35)"
                    }})})
                })
        ]
    }, it.id));

    return SP_JSX.jsxs(SP_JSX.Fragment, {
        children: [
            SP_JSX.jsx("style", {children: WB_CSS}),
            SP_JSX.jsx("div", {style: {height: "6px", flexShrink: 0}}),
            SP_JSX.jsxs(DFL.PanelSection, {
                title: "插件管理器",
                children: [
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsxs("div", {style: {display: "flex", gap: 8, alignItems: "center"}, children: [
                            SP_JSX.jsx(PluginIcon, {size: 15}),
                            SP_JSX.jsx(WbBtn, {onClick: () => void load(), children: "刷新列表"}),
                            sortMode
                                ? SP_JSX.jsxs(SP_JSX.Fragment, {children: [
                                    SP_JSX.jsx(WbBtn, {variant: "primary", busy: busy === "__order__", onClick: () => void saveOrder(), children: "保存排序"}),
                                    SP_JSX.jsx(WbBtn, {onClick: () => setSortMode(false), children: "完成"})
                                ]})
                                : SP_JSX.jsx(WbBtn, {onClick: () => setSortMode(true), children: "排序模式"})
                        ]})
                    }),
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsx("div", {style: netHint, children: "每一行是一个插件：关闭开关=彻底停用全部功能，打开即恢复；「排序模式」按 ↑↓ 调顺序，保存后侧边栏同步（重启加载器约 2 秒）。黄色=特别重要。"})
                    })
                ]
            }),
            SP_JSX.jsxs(DFL.PanelSection, {
                title: "已安装的插件（" + items.length + "）",
                children: items.length
                    ? rows
                    : SP_JSX.jsx(DFL.PanelSectionRow, {children: SP_JSX.jsx("div", {style: hintStyle, children: "没有发现插件"})})
            }),
            SP_JSX.jsxs(DFL.PanelSection, {
                title: "插件介绍",
                children: [
                    SP_JSX.jsx(DFL.PanelSectionRow, {
                        children: SP_JSX.jsxs("div", {style: {
                            background: "rgba(255,255,255,0.05)", borderRadius: 9,
                            border: "1px solid rgba(255,255,255,0.10)", padding: "10px 12px"
                        }, children: [
                            SP_JSX.jsx("div", {style: {
                                fontSize: 13, fontWeight: 700,
                                color: cur && cur.important ? "#ffd166" : "#ffffff"
                            }, children: cur ? cur.name : "—"}),
                            SP_JSX.jsx("div", {style: {fontSize: 10.5, color: "#94a3b8", marginTop: 3}, children: cur
                                ? ("v" + (cur.version || "?") + " · " + (cur.author || "未知作者") + " · " + (cur.enabled ? "已启用" : "已停用"))
                                : ""}),
                            SP_JSX.jsx("div", {style: {
                                fontSize: 11.5, color: "#cbd5e1", marginTop: 7,
                                lineHeight: 1.55, whiteSpace: "pre-wrap", wordBreak: "break-word"
                            }, children: cur && cur.desc ? cur.desc : "点击上方任意插件，这里显示它的功能介绍。"}),
                            cur && cur.important ? SP_JSX.jsx("div", {style: {
                                fontSize: 10.5, color: "#e0b040", marginTop: 7
                            }, children: "⚠ 特别重要：停用会让上述功能全部失效，所以停用前会要求再确认一次。"}) : null
                        ]})
                    }),
                    msg ? SP_JSX.jsx(DFL.PanelSectionRow, {children: SP_JSX.jsx("div", {style: statusLine, children: msg})}) : null
                ]
            })
        ]
    });
}

var index = definePlugin(() => ({
    name: PLUGIN_TITLE,
    titleView: SP_JSX.jsx("div", {className: DFL.staticClasses.Title, children: PLUGIN_TITLE}),
    icon: SP_JSX.jsx(PluginIcon, {size: 18, color: "currentColor"}),
    content: SP_JSX.jsx(PMPanel, {}),
    onDismount() {}
}));

export { index as default };
