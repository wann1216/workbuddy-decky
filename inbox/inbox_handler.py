#!/usr/bin/python3 -S
# -*- coding: utf-8 -*-
"""掌机收件箱的「一次性请求处理器」

由 socat 每个连接起一次、处理完就退出，所以没有常驻内存。
协议：HTTP/1.1，只处理单个请求，回完即关。

路由（与之前保持一致，面板/后端无需改动）：
    GET  /                      → 302 到 /i/<token>/
    GET  /i/<token>/            → 手机页面
    GET  /i/<token>/items       → 待收取列表 JSON
    GET  /i/<token>/ack?id=…    → 标记已收取
    POST /i/<token>/send        → 收文字 + 附件
    GET  /qr.png                → 二维码 PNG（预生成，缺失时现生成）
    GET  /healthz               → 健康检查
"""
import base64
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

_INSTALLER = None
_INSTALLER_ERR = ""
_DT = None
_DT_ERR = ""


def get_decky_tools():
    """Decky 工具层（状态/备份/回滚/守护）。和 installer 分开拿，互不影响。"""
    global _DT, _DT_ERR
    if _DT is not None:
        return _DT
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import decky_tools as _mod  # noqa: PLC0415
        _DT = _mod
    except Exception as exc:  # noqa: BLE001
        _DT_ERR = repr(exc)
    return _DT


def get_installer():
    """按需导入安装执行层：只有 send / jobs / rollback / exec 才付这份开销。"""
    global _INSTALLER, _INSTALLER_ERR
    if _INSTALLER is not None:
        return _INSTALLER
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import installer as _mod  # noqa: PLC0415
        _INSTALLER = _mod
    except Exception as exc:  # noqa: BLE001
        _INSTALLER_ERR = repr(exc)
    return _INSTALLER

HOME = Path.home()
INBOX = HOME / "WorkBuddy-inbox"
STATE = HOME / ".config" / "wb-inbox"
TOKEN_FILE = STATE / "token"
PORT = int(os.environ.get("WB_INBOX_PORT", "8790"))
MAX_BODY = 700 * 1024 * 1024
MAX_FILE = 512 * 1024 * 1024


def token():
    try:
        t = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if t:
            return t
    except OSError:
        pass
    t = base64.urlsafe_b64encode(os.urandom(9)).decode().rstrip("=")
    STATE.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(t, encoding="utf-8")
    try:
        TOKEN_FILE.chmod(0o600)
    except OSError:
        pass
    return t


TOKEN = token()


def lan_ip():
    best = ""
    try:
        import fcntl
        import struct
        for _i, name in __import__("socket").if_nameindex():
            import socket as _s
            s = _s.socket(_s.AF_INET, _s.SOCK_DGRAM)
            try:
                ip = _s.inet_ntoa(fcntl.ioctl(
                    s.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))[20:24])
            except OSError:
                ip = ""
            finally:
                s.close()
            if not ip or ip.startswith("127."):
                continue
            if ip.startswith(("192.168.", "10.", "172.16.", "172.17.", "172.18.", "172.19.",
                              "172.2", "172.30.", "172.31.")):
                return ip
            if not best and not ip.startswith(("198.18.", "198.19.", "169.254.")):
                best = ip
    except Exception:  # noqa: BLE001
        pass
    return best


IP = lan_ip()
BASE_URL = "http://%s:%d/i/%s/" % (IP or "127.0.0.1", PORT, TOKEN)


PAGE = """<!doctype html><html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light">
<meta name="theme-color" content="#ffffff">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<title>发到掌机</title>
<style>
:root{
  color-scheme:light;
  --ink:#1d1d1f; --sub:#6e6e73; --faint:#86868b;
  --line:#d2d2d7; --hair:#e8e8ed; --fill:#f5f5f7;
  --blue:#0071e3; --blue-hi:#0077ed; --green:#0a7d33; --red:#d70015;
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{background:#fff}
body{
  margin:0;color:var(--ink);
  font:400 17px/1.47 -apple-system,BlinkMacSystemFont,"SF Pro Text","SF Pro Display",
       "Helvetica Neue","PingFang SC","Hiragino Sans GB","Microsoft YaHei",system-ui,sans-serif;
  -webkit-font-smoothing:antialiased;-webkit-text-size-adjust:100%;
  padding:max(26px,env(safe-area-inset-top)) 20px calc(34px + env(safe-area-inset-bottom));
}
.wrap{max-width:560px;margin:0 auto}
.eyebrow{margin:0 0 10px;font-size:12px;font-weight:600;letter-spacing:.085em;
         text-transform:uppercase;color:var(--faint)}
h1{margin:0 0 8px;font-size:34px;line-height:1.1;font-weight:700;letter-spacing:-.022em}
.sub{margin:0 0 24px;font-size:15px;line-height:1.5;color:var(--sub)}
.card{background:#fff}
textarea{display:block;width:100%;min-height:150px;padding:15px 16px;margin:0;
  border:1px solid var(--line);border-radius:14px;background:#fff;color:var(--ink);
  font-family:inherit;font-size:17px;line-height:1.47;resize:vertical;appearance:none;
  transition:border-color .18s ease,box-shadow .18s ease}
textarea::placeholder{color:#a1a1a6}
textarea:focus{outline:none;border-color:var(--blue);box-shadow:0 0 0 4px rgba(0,113,227,.13)}
.actions{display:flex;gap:10px;margin-top:14px}
.btn{flex:1 1 0;min-height:50px;padding:0 14px;border:0;border-radius:980px;
  font-family:inherit;font-size:17px;font-weight:500;line-height:1;cursor:pointer;
  /* 窄屏下「发到收件箱」这种 5 个字会被挤成两行，统一不换行 */
  white-space:nowrap;
  transition:background .16s ease,transform .12s ease,opacity .16s ease}
/* 这两个是并排的次要按钮，字多，缩一号防止溢出 */
.actions .btn{font-size:15.5px}
.btn:active{transform:scale(.98)}
.btn.ghost{background:var(--fill);color:var(--ink)}
.btn.ghost:hover{background:#ebebef}
.btn.primary{background:var(--blue);color:#fff}
.btn.primary:hover{background:var(--blue-hi)}
.btn.primary:disabled{opacity:.42;cursor:default;transform:none}
#file{display:none}
.files{margin-top:12px;font-size:13px;line-height:1.5;color:var(--sub);word-break:break-all}
.files:empty{display:none}
.msg{margin-top:14px;font-size:15px;line-height:1.5;min-height:22px;color:var(--sub)}
.ok{color:var(--green)}
.err{color:var(--red)}
.foot{margin:26px 0 0;font-size:12px;line-height:1.6;color:var(--faint)}
/* ---- 对话记录（与面板同一份数据） ---- */
.head{display:flex;align-items:baseline;justify-content:space-between;gap:12px;margin:0 0 12px}
.head h2{margin:0;font-size:17px;font-weight:600;letter-spacing:-.01em}
.head .count{font-size:13px;color:var(--faint)}
.chat{display:flex;flex-direction:column;gap:12px;max-height:min(46vh,380px);
      overflow-y:auto;-webkit-overflow-scrolling:touch;padding:2px 2px 4px;
      transition:max-height .22s ease}
.chat.short{max-height:none;overflow:visible}
.row{display:flex;flex-direction:column;max-width:100%}
.row.me{align-items:flex-end}
.row.ai{align-items:flex-start}
.bubble{max-width:86%;padding:10px 14px;border-radius:18px;
        font-size:15.5px;line-height:1.5;white-space:pre-wrap;word-break:break-word}
.bubble.me{background:var(--blue);color:#fff;border-bottom-right-radius:6px}
.bubble.ai{background:var(--fill);color:var(--ink);border-bottom-left-radius:6px}
.bubble.errb{background:#fff2f2;color:#b3261e}
.when{margin:4px 6px 0;font-size:11px;color:var(--faint);letter-spacing:.01em}
.empty{padding:20px 0;text-align:center;font-size:14px;color:var(--faint)}
.more{display:none;width:100%;margin-top:14px;padding:11px 0;border:0;border-radius:11px;
      background:var(--fill);color:var(--blue);font-family:inherit;font-size:14.5px;
      font-weight:500;cursor:pointer}
.more.on{display:block}
.more:active{background:#ebebef}
.card + .card{margin-top:14px}
/* ---- 直接对话 ---- */
.chat.short{max-height:none;overflow:visible}
.chat.short .bubble{max-width:88%}
/* 「直接对话」是整宽主按钮：和上面那个输入框共用内容，
   不再单独摆一个 textarea（手机上两个框容易搞错往哪写）。 */
.btn.wide{width:100%;margin-top:10px}
/* 整宽次要按钮（发到收件箱）放最后，字要能被看清，别用太淡的灰 */
.btn.ghost.wide{background:var(--fill)}
.btn[disabled]{opacity:.5;cursor:default}
.hint{margin:9px 2px 0;font-size:13.5px;line-height:1.5;color:var(--muted)}
/* ---- 掌机维护（折叠） ---- */
details.maint{margin:14px 0 0;border:1px solid var(--hair);border-radius:18px;background:#fff;
  transition:border-color .2s ease}
details.maint[open]{border-color:var(--line)}
details.maint>summary{list-style:none;cursor:pointer;padding:15px 18px;display:flex;
  align-items:center;justify-content:space-between;gap:12px;font-size:15.5px;font-weight:500}
details.maint>summary::-webkit-details-marker{display:none}
details.maint>summary .arrow{color:var(--faint);font-size:13px;transition:transform .2s ease}
details.maint[open]>summary .arrow{transform:rotate(90deg)}
.mbody{padding:0 18px 18px}
.mline{font-size:14px;line-height:1.55;color:var(--sub);padding:10px 0;border-top:1px solid var(--hair)}
.mline b{color:var(--ink);font-weight:600}
.mbtns{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
.mbtns .btn{flex:1 1 auto;min-height:42px;font-size:14.5px;padding:0 16px}
.mbtns .btn[disabled]{opacity:.45;cursor:default}
.sel{min-height:42px;padding:0 12px;border:1px solid var(--line);border-radius:11px;
  background:#fff;color:var(--ink);font-family:inherit;font-size:14px;flex:0 0 auto}
.mmsg{margin-top:10px;font-size:13.5px;line-height:1.55;color:var(--sub);white-space:pre-wrap}
.mmsg.ok{color:var(--green)}
.mmsg.err{color:var(--red)}
@media (min-width:700px){
  body{padding:56px 24px 72px}
  h1{font-size:40px}
  .card{padding:24px;border:1px solid var(--hair);border-radius:20px;
        box-shadow:0 12px 34px rgba(0,0,0,.055)}
  .foot{text-align:center}
}
</style>
</head>
<body>
<main class="wrap">
  <p class="eyebrow">WorkBuddy</p>
  <h1>发到掌机</h1>
  <p class="sub">文字和附件都会存进掌机收件箱，那边会自动读走。</p>
  <section class="card">
    <textarea id="text" placeholder="想对掌机说什么？比如：把刚才的截图发我 / 帮我看看这个文件"></textarea>
    <div class="actions">
      <button id="pick" class="btn ghost" type="button">选择附件</button>
      <!-- 直接对话放上面一排：手机上手指够得着，回车也是发它 -->
      <button id="talkBtn" class="btn ghost" type="button">直接对话</button>
    </div>
    <!-- 发到收件箱退到下面整宽——带附件时才用它，属于次要路径 -->
    <button id="send" class="btn ghost wide" type="button">发到收件箱</button>
    <!-- 对话结果就显示在这张卡片里（原来单独一张「直接对话」卡已删）。
         空的 div 不占高度，只有真的发了对话才出现气泡。 -->
    <div class="chat short" id="talk" style="margin-top:14px"></div>
    <!-- 三个按钮统一用 ghost（浅灰底 + 深色字），跟页面其它浅灰控件一致；
         原来「直接对话」用 primary 蓝底，在浅色页面上过于跳，用户要求改掉。 -->
    <p class="hint">回车发到收件箱；Shift+回车换行。想直接对话请点「直接对话」。</p>
    <input id="file" type="file" multiple>
    <div id="files" class="files"></div>
    <div id="msg" class="msg"></div>
  </section>

  <section class="card" id="chatCard" style="margin-top:14px">
    <div class="head">
      <h2>对话记录</h2>
      <span class="count" id="chatCount"></span>
    </div>
    <div class="chat" id="chat"></div>
    <button class="more" id="chatMore" type="button"></button>
  </section>

  <details class="maint" id="maint">
    <summary><span>掌机维护</span><span id="maintBrief" class="count">读取中…</span></summary>
    <div class="mbody">
      <div class="mline" id="deckyLine">读取中…</div>
      <div class="mline" id="verLine"></div>
      <div class="mline" id="guardLine"></div>
      <div class="mbtns">
        <button class="btn ghost" type="button" data-cmd="decky-refresh">刷新插件栏</button>
        <button class="btn ghost" type="button" data-cmd="decky-repair">修复 Decky</button>
        <button class="btn ghost" type="button" id="snapBtn" data-cmd="decky-backup">建立回滚点</button>
      </div>
      <div class="mbtns">
        <select class="sel" id="rbSel"></select>
        <button class="btn ghost" type="button" id="rbBtn">回滚到上一版</button>
      </div>
      <div class="mline" style="font-size:12.5px;color:#86868b;border-top:0;padding-top:4px">
        回滚点会自动保存：每 10 分钟检查一次，只有确认 Decky 能正常响应时才存；
        发现跑不起来会自动拉起，还不行就自动退回上一个验证过能用的版本。
      </div>
      <div class="mmsg" id="maintMsg"></div>
    </div>
  </details>

  <p class="foot">关掉页面即结束 · 掌机端会自动读取</p>
</main>
<script>
const TOKEN=%%TOKEN%%, API='/i/'+TOKEN+'/send';
const $=s=>document.querySelector(s);
let picked=[];
$('#pick').onclick=()=>$('#file').click();
$('#file').onchange=e=>{picked=[...e.target.files];
  $('#files').textContent=picked.length?('已选 '+picked.length+' 个：'+picked.map(f=>f.name).join('、')):'';};
function readAsB64(f){return new Promise((res,rej)=>{const r=new FileReader();
  r.onload=()=>res(String(r.result).split(',')[1]||'');r.onerror=rej;r.readAsDataURL(f);});}
// 进度条（动态插入，避免改 HTML 结构）
(function(){
  const m=document.querySelector('#msg');
  if(!m||document.querySelector('#bar')) return;
  const b=document.createElement('div');
  b.id='bar';
  b.style.cssText='display:none;height:4px;border-radius:2px;background:#e8e8ed;margin:12px 0 0;overflow:hidden';
  const f2=document.createElement('div');
  f2.id='fill';
  f2.style.cssText='height:100%;width:0;background:#0071e3;border-radius:2px;transition:width .2s';
  b.appendChild(f2);
  m.parentNode.insertBefore(b, m.nextSibling);
})();
function setBar(pct){
  const b=document.querySelector('#bar'), f=document.querySelector('#fill');
  if(!b||!f) return;
  b.style.display='block'; f.style.width=Math.max(0,Math.min(100,pct))+'%';
}
function hideBar(){ const b=document.querySelector('#bar'); if(b) b.style.display='none'; }

function putStream(f,text){
  // 8MB 分片 + 失败重试 + 跨刷新续传（dir 记在 localStorage）
  const CH=8*1024*1024;
  const key='wbup:'+f.name+':'+f.size;
  const base0='http://'+location.hostname+':8791/u/'+TOKEN+
    '?name='+encodeURIComponent(f.name)+'&text='+encodeURIComponent(text||'');
  return (async()=>{
    let dir=localStorage.getItem(key)||'';
    let off=0;
    try{ await fetch('/wake',{cache:'no-store'}); }catch(e){}
    setBar(0);
    $('#msg').textContent='准备上传 '+f.name+'…';
    try{
      // 先按记录的 dir 找；没有记录就不带 dir，让服务端全盘找同名 .part
      const r=await fetch(base0+'/stat?name='+encodeURIComponent(f.name)+
                          (dir?('&dir='+dir):''),{cache:'no-store'});
      const d=await r.json();
      if(d.ok&&d.have>0&&d.have<=f.size){
        dir=d.dir||dir; off=d.have;
        $('#msg').textContent='续传 '+f.name+'  从 '+Math.round(off/f.size*100)+'%';
        localStorage.setItem(key,dir);
      }else if(!dir){ dir='u'+Date.now().toString(36)+Math.random().toString(36).slice(2,6);
        localStorage.setItem(key,dir); }
    }catch(e){ if(!dir){ dir='u'+Date.now().toString(36)+Math.random().toString(36).slice(2,6);
      localStorage.setItem(key,dir); } }
    if(!dir){ dir='u'+Date.now().toString(36)+Math.random().toString(36).slice(2,6);
      localStorage.setItem(key,dir); }
    const base=base0+'&dir='+dir;
    while(off<f.size){
      const end=Math.min(off+CH,f.size);
      const blob=f.slice(off,end);
      let ok=false;
      for(let t=0;t<3&&!ok;t++){
        try{
          const r=await fetch(base+'&offset='+off+'&final='+(end>=f.size?'1':'0'),
                              {method:'POST',body:blob});
          const d=await r.json();
          if(!d.ok) throw new Error(d.error||'分片失败');
          ok=true; off=end;
        }catch(e){
          if(t===2) throw e;
          $('#msg').textContent='重试 '+f.name+' ('+(t+1)+'/3)…';
          await new Promise(r=>setTimeout(r,800));
        }
      }
      const pct=Math.round(off/f.size*100);
      $('#msg').textContent='上传 '+f.name+'  '+pct+'%';
      setBar(pct);
    }
    localStorage.removeItem(key);
    setBar(100);
    return {ok:true};
  })();
}
// 发到收件箱（回车默认走这里，见下方 keydown）
const sendToInbox=async()=>{
  const text=$('#text').value.trim();
  if(!text && picked.length===0){$('#msg').className='err';$('#msg').textContent='写点内容或选个附件';return;}
  $('#send').disabled=true;$('#msg').className='';$('#msg').textContent='发送中…';
  try{
    const big=picked.filter(f=>f.size>=20*1024*1024);
    const small=picked.filter(f=>f.size<20*1024*1024);
    for(const f of big){ await putStream(f,text); }   // 大文件：流式直传
    const files=[];
    for(const f of small){ files.push({name:f.name,data:await readAsB64(f)}); }
    if(big.length && !text && !small.length){ $('#msg').className='ok';
      $('#msg').textContent='已上传 '+big.length+' 个大文件 ✓'; picked=[]; $('#files').textContent='';
      $('#file').value=''; return; }
    const r=await fetch(API,{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({text:text,files:files})});
    const d=await r.json();
    if(!d.ok) throw new Error(d.error||'发送失败');
    $('#msg').className='ok';$('#msg').textContent='已发送 ✓'+(d.files?('（'+d.files+' 个附件）'):'');
    $('#text').value='';picked=[];$('#files').textContent='';$('#file').value='';
  }catch(e){$('#msg').className='err';$('#msg').textContent='失败：'+e.message;}
  finally{$('#send').disabled=false;}
  // 插件端记录到自己那一行需要一点时间，稍后再拉一次
  setTimeout(()=>{ void loadHist(); }, 2500);
};
$('#send').onclick=()=>void sendToInbox();
// ---------------- 对话记录（和面板里的「对话记录」是同一份 chat.jsonl） ----------------
const HAPI='/i/'+TOKEN+'/history';
const SHOW_DEFAULT=3;
let histAll=[], histOpen=false;

function hhmm(t){
  if(!t) return '';
  const d=new Date(t*1000), p=n=>String(n).padStart(2,'0');
  const sameDay=new Date().toDateString()===d.toDateString();
  return (sameDay?'':(d.getMonth()+1)+'/'+d.getDate()+' ') + p(d.getHours())+':'+p(d.getMinutes());
}

function renderHist(){
  const box=document.querySelector('#chat'), cnt=document.querySelector('#chatCount'),
        more=document.querySelector('#chatMore');
  if(!box) return;
  box.innerHTML='';
  if(!histAll.length){
    const e=document.createElement('div');
    e.className='empty'; e.textContent='还没有对话记录';
    box.appendChild(e);
    if(cnt) cnt.textContent='';
    if(more){ more.classList.remove('on'); more.textContent=''; }
    return;
  }
  const list = histOpen ? histAll : histAll.slice(-SHOW_DEFAULT);
  list.forEach(m=>{
    const row=document.createElement('div');
    row.className='row ' + (m.role==='user'?'me':'ai');
    const b=document.createElement('div');
    b.className='bubble ' + (m.role==='user'?'me':'ai');
    b.textContent=m.text;                    // 只用 textContent，不拼 HTML
    const w=document.createElement('div');
    w.className='when'; w.textContent=(m.role==='user'?'你':'WorkBuddy')+' · '+hhmm(m.t);
    row.appendChild(b); row.appendChild(w);
    box.appendChild(row);
  });
  if(cnt) cnt.textContent=histAll.length+' 条';
  if(more){
    const hiddenN=histAll.length-SHOW_DEFAULT;
    if(hiddenN>0 || histOpen){
      more.classList.add('on');
      more.textContent = histOpen ? '收起' : ('查看更早的 '+hiddenN+' 条');
    } else {
      more.classList.remove('on'); more.textContent='';
    }
  }
  // 展开时滚到底部（最新一条）；收起时不滚，避免页面自己跳
  if(histOpen) box.scrollTop=box.scrollHeight;
}

let histEtag='';
async function loadHist(){
  try{
    const hd={};
    if(histEtag) hd['If-None-Match']=histEtag;
    const r=await fetch(HAPI+'?limit=100',{cache:'no-store',headers:hd});
    // 304：内容没变，连 DOM 都不用动
    if(r.status===304) return;
    const et=r.headers.get('ETag');
    if(et) histEtag=et;
    const d=await r.json();
    if(d && d.ok){
      const atBottom = (()=>{ const b=document.querySelector('#chat');
        return !b || (b.scrollHeight-b.scrollTop-b.clientHeight)<40; })();
      histAll=d.items||[];
      renderHist();
      if(atBottom){ const b=document.querySelector('#chat'); if(b) b.scrollTop=b.scrollHeight; }
    }
  }catch(e){ /* 静默：拉不到就保持原样 */ }
}

const moreBtn=document.querySelector('#chatMore');
if(moreBtn) moreBtn.onclick=()=>{ histOpen=!histOpen; renderHist();
  if(histOpen){ const b=document.querySelector('#chat'); if(b) b.scrollTop=b.scrollHeight; } };

void loadHist();
// 页面可见时每 8 秒刷新一次（面板那边答完，这里能看到）
// 轮询：原来 8 秒一次，每次都要在掌机上 fork 一个 python（约 0.15s CPU）。
// 改成 25 秒；页面隐藏时完全停（手机揣兜里不再空转），回到前台立刻补一次。
setInterval(()=>{ if(!document.hidden) void loadHist(); }, 25000);
document.addEventListener('visibilitychange',()=>{ if(!document.hidden) void loadHist(); });
// ---------------- 直接对话：走 /chat，绕开 Decky 面板 ----------------
const CAPI='/i/'+TOKEN+'/chat';
const DAPI='/i/'+TOKEN+'/decky';
const EAPI='/i/'+TOKEN+'/exec';

function talkAdd(who, text){
  const box=document.querySelector('#talk');
  if(!box) return null;
  const row=document.createElement('div');
  row.className='row '+(who==='me'?'me':'ai');
  const b=document.createElement('div');
  b.className='bubble '+(who==='me'?'me':'ai');
  b.textContent=text;
  row.appendChild(b);
  box.appendChild(row);
  row.scrollIntoView({block:'nearest'});
  return b;
}

async function askSend(){
  // 和「发到收件箱」共用顶部那个输入框（页面上只有一个 textarea）
  const ta=document.querySelector('#text'), btn=document.querySelector('#talkBtn');
  const text=(ta && ta.value || '').trim();
  if(!text){
    // 空内容不报错：把光标送回输入框，提示一句就行
    if(ta){ ta.focus(); ta.scrollIntoView({block:'center',behavior:'smooth'}); }
    const m=document.querySelector('#msg');
    if(m){ m.className=''; m.textContent='在上面输入要问的内容'; }
    return;
  }
  const hadFiles=(typeof picked!=='undefined' && picked && picked.length);
  if(hadFiles){
    // 附件走不了对话接口：这时回车等同于点「发到收件箱」，
    // 让文字和附件一起落到收件箱，而不是弹个提示让用户再点一次。
    const sb=document.querySelector('#send');
    if(sb) sb.click();
    return;
  }
  talkAdd('me', text);
  ta.value='';
  const m0=document.querySelector('#msg');
  if(m0){ m0.className=''; m0.textContent=''; }
  // 发完把视角带到气泡区，否则手机上点完看不出有反应。
  // 原来的 #talkCard 独立卡片已删，容器 #talk 现在就在发送卡片里。
  const box0=document.querySelector('#talk');
  if(box0) box0.scrollIntoView({block:'nearest',behavior:'smooth'});
  const old=btn.textContent;
  btn.disabled=true; btn.textContent='思考中…';
  const b=talkAdd('ai','思考中…');
  try{
    const r=await fetch(CAPI,{method:'POST',headers:{'Content-Type':'application/json'},
                             body:JSON.stringify({text})});
    const d=await r.json();
    if(b){
      b.textContent = d.ok ? (d.content || '（没有内容）') : ('失败：' + (d.error || ''));
      if(!d.ok) b.classList.add('errb');
    }
  }catch(e){
    if(b) b.textContent='请求失败：'+e.message;
  }finally{
    btn.disabled=false; btn.textContent=old;
  }
}

const _talkBtn=document.querySelector('#talkBtn');
if(_talkBtn) _talkBtn.onclick=()=>void askSend();

// 回车 = **发到收件箱**（用户要求，原来错发成了直接对话）；
// Shift+回车换行。手机软键盘的「发送/确定」也走这里。
// keyCode===229 用来判中文输入法的候选确认，避免选词时误发。
const _ta=document.querySelector('#text');
if(_ta) _ta.addEventListener('keydown', e=>{
  if(e.key!=='Enter' || e.shiftKey || e.isComposing || e.keyCode===229) return;
  e.preventDefault();
  void sendToInbox();
});

// ---------------- 掌机维护 ----------------
const ESC=s=>String(s==null?'':s).replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

function verdictText(st){
  if(!st) return '读取不到状态';
  if(!st.loader_running) return 'loader 没在运行';
  if(!st.api_alive) return 'loader 在跑但 API 没响应';
  if(!st.steam_running) return 'Decky 正常，但 Steam 没起（看不到插件栏）';
  return '正常';
}

async function loadDecky(){
  const line=document.querySelector('#deckyLine');
  const brief=document.querySelector('#maintBrief');
  const vers=document.querySelector('#verLine');
  const sel=document.querySelector('#rbSel');
  if(!line) return;
  try{
    const d=await (await fetch(DAPI,{cache:'no-store'})).json();
    if(!d.ok){ line.textContent='读取失败：'+(d.error||''); if(brief) brief.textContent='异常'; return; }
    const st=d.status||{}, vs=d.versions||{};
    const plugins=st.plugins||[];
    const wb=plugins.find(x=>x.dir==='workbuddy');
    const cur=(vs.current||'?');
    const okAll=!!st.loader_running && !!st.api_alive;

    const parts=[];
    parts.push('<b>Decky '+ESC(cur)+'</b>');
    parts.push(st.loader_running?('loader 在跑（'+((st.loader_pids||[]).length)+' 个进程）'):'loader 没在运行');
    parts.push(st.api_alive?'1337 API 正常':'1337 API 无响应');
    parts.push(st.steam_running?'Steam 在跑':'Steam 没起');
    line.innerHTML=parts.join(' · ');

    if(vers){
      const list=[];
      if(wb){
        list.push('插件 <b>'+ESC(wb.name||wb.dir)+' '+ESC(wb.version||'?')+'</b>'+
                  (wb.disabled?' · <span style="color:#d70015">已禁用</span>':'')+
                  (wb.last_load?(' · 最近加载 '+ESC(wb.last_load)):''));
      }else{
        list.push('<span style="color:#d70015">插件目录里没有 workbuddy</span>');
      }
      const others=plugins.filter(x=>x.dir!=='workbuddy').map(x=>ESC(x.dir));
      if(others.length) list.push('其它插件：'+others.join('、'));
      vers.innerHTML=list.join('<br>');
    }

    if(brief) brief.textContent = okAll ? ('正常 · '+cur) : ('异常 · '+verdictText(st));

    // 自动守护：让用户看到「不用管，它自己在存」
    const gl=document.querySelector('#guardLine');
    if(gl){
      const g=d.guard||{};
      if(g.ok===false){
        gl.innerHTML='自动回滚点：<b>读取失败</b> ' + ESC(g.error||'');
      }else{
        const on = (g.enabled==='enabled' && g.active==='active');
        const bits=[];
        bits.push('自动回滚点：<b>'+(on?'已开启':'未开启')+'</b>');
        bits.push(g.interval||'每 10 分钟');
        if(g.next && on) bits.push('下次 '+ESC(String(g.next).replace('T',' ').slice(0,16)));
        gl.innerHTML=bits.join(' · ');
        if(g.last_rollback){
          gl.innerHTML += '<br><span style="color:#0a7d33">最近自动恢复：'+ESC(g.last_rollback.replace(/^.*?\\s{2}/,''))+'</span>';
        }
      }
    }

    // 回滚下拉：当前版本置顶并标注，其余按备份列出
    if(sel){
      const backups=(vs.versions||[]).filter(v=>!v.active);
      sel.innerHTML='';
      const o0=document.createElement('option');
      o0.value=''; o0.textContent = backups.length? '（上一个版本）' : '（没有备份）';
      sel.appendChild(o0);
      backups.forEach(v=>{
        const o=document.createElement('option');
        o.value=v.version;
        o.textContent=v.version+' · '+(v.size/1048576).toFixed(0)+'MB';
        sel.appendChild(o);
      });
      sel.disabled = backups.length===0;
      const sb=document.querySelector('#snapBtn');
      if(sb){
        sb.style.display = backups.length ? 'none' : '';
        sb.textContent = '建立回滚点（当前 '+cur+'）';
      }
    }
  }catch(e){
    line.textContent='读取失败：'+e.message;
    if(brief) brief.textContent='异常';
  }
}

async function runCmd(cmd, arg){
  const msg=document.querySelector('#maintMsg');
  const btns=[...document.querySelectorAll('#maint .btn')];
  if(msg){ msg.className='mmsg'; msg.textContent='执行中…（重启 Decky 最长约 35 秒，别关页面）'; }
  btns.forEach(b=>b.disabled=true);
  try{
    const q='/i/'+TOKEN+'/exec?cmd='+encodeURIComponent(cmd)+(arg?('&arg='+encodeURIComponent(arg)):'');
    const d=await (await fetch(q,{cache:'no-store'})).json();
    const ok=!!d.ok;
    if(msg){
      msg.className='mmsg '+(ok?'ok':'err');
      let out=d.message || d.error || (ok?'完成':'失败');
      if(d.steps && d.steps.length){
        out += (out?'\\n\\n':'') + d.steps.map(x=>(x.ok?'· ':'× ')+x.text).join('\\n');
      }
      msg.textContent=out;
    }
  }catch(e){
    if(msg){ msg.className='mmsg err'; msg.textContent='请求失败：'+e.message; }
  }finally{
    btns.forEach(b=>b.disabled=false);
    void loadDecky();
  }
}

document.querySelectorAll('#maint [data-cmd]').forEach(b=>{
  b.onclick=()=>void runCmd(b.getAttribute('data-cmd'), '');
});
const _rb=document.querySelector('#rbBtn');
if(_rb) _rb.onclick=()=>{
  const sel=document.querySelector('#rbSel');
  const v=sel && sel.value ? sel.value : '';
  const label = v ? ('回滚到 '+v) : '回滚到上一个版本';
  if(!confirm(label+'？\\n会先备份当前版本，失败了还能再回滚回来。')) return;
  void runCmd('decky-rollback', v);
};
const _maint=document.querySelector('#maint');
if(_maint) _maint.addEventListener('toggle', ()=>{ if(_maint.open) void loadDecky(); });
void loadDecky();

</script>
</body></html>
"""


NOT_FOUND_PAGE = """<!doctype html><html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light">
<meta name="theme-color" content="#ffffff">
<title>链接已失效</title>
<style>
:root{color-scheme:light}
*{box-sizing:border-box}
html,body{background:#fff}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
  padding:32px 24px;color:#1d1d1f;text-align:center;
  font:400 17px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",
       "PingFang SC","Hiragino Sans GB","Microsoft YaHei",system-ui,sans-serif;
  -webkit-font-smoothing:antialiased}
.box{max-width:420px}
.mark{width:60px;height:60px;margin:0 auto 22px;border-radius:18px;background:#f5f5f7;
  display:flex;align-items:center;justify-content:center;
  font-size:26px;font-weight:600;color:#86868b}
h1{margin:0 0 10px;font-size:24px;line-height:1.2;font-weight:700;letter-spacing:-.015em}
p{margin:0;font-size:15px;line-height:1.6;color:#6e6e73}
</style>
</head>
<body>
<div class="box">
  <div class="mark">!</div>
  <h1>链接不完整或已失效</h1>
  <p>回到掌机面板重新扫一次二维码，地址里要带那串随机访问码。</p>
</div>
</body></html>
"""


CHAT_LOG = HOME / ".local" / "share" / "workbuddy-decky" / "chat.jsonl"
# 与插件侧保持一致：容忍模型少写 `>`、`<< ACTION` 中间带空格。
# 这里只用于「抹掉残留标记」，宽一点没有副作用（它不执行任何东西）。
_ACTION_RE = re.compile(r"<<\s*ACTION\s*\{.*?\}\s*>{0,2}", re.S)


def _load_plugin_main():
    """加载插件后端（~/homebrew/plugins/workbuddy/main.py）。

    这条路是「Decky 挂了也能聊」的关键：插件后端就是普通 python，
    不需要 Decky 进程、不需要面板，直接 import 就能调 chat_sync。
    """
    import importlib.util
    p = HOME / "homebrew" / "plugins" / "workbuddy" / "main.py"
    if not p.is_file():
        return None, "插件文件不在：%s" % p
    try:
        name = "wb_plugin_web"
        if name in sys.modules:
            return sys.modules[name], ""
        # 跳过插件里的启动自检：它是模块级调用，而这里每个 HTTP 请求
        # 都是新进程、都会重新 import，不跳过的话每个请求多两次外网连接。
        os.environ.setdefault("WB_SKIP_SELFTEST", "1")
        spec = importlib.util.spec_from_file_location(name, str(p))
        m = importlib.util.module_from_spec(spec)
        sys.modules[name] = m
        spec.loader.exec_module(m)
        return m, ""
    except Exception as exc:  # noqa: BLE001
        return None, "%s: %s" % (type(exc).__name__, exc)


def plugin_chat(text):
    """网页端直接对话：复用插件后端的 chat_sync + 收件箱上下文 + 动作执行。"""
    text = (text or "").strip()
    if not text:
        return {"ok": False, "error": "消息是空的"}
    m, err = _load_plugin_main()
    if m is None:
        return {"ok": False, "error": "插件后端加载失败（%s）" % err}
    try:
        res = m.chat_sync([{"role": "user", "content": text}])
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "对话失败：%s: %s" % (type(exc).__name__, exc)}
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "模型没有返回内容"}

    content = res.get("content") or ""
    try:
        clean, acts = m.extract_actions(content)
    except Exception:  # noqa: BLE001
        clean, acts = content, []

    out = {"ok": True, "content": clean, "model": res.get("model") or ""}
    if acts:
        inst = get_installer()
        results = []
        for a in acts[:3]:
            if inst is None:
                r = {"ok": False, "error": "installer 未加载：%s" % _INSTALLER_ERR}
            else:
                r = inst.exec_host(a.get("cmd", ""), a.get("arg", ""))
            results.append({"cmd": a.get("cmd", ""), "arg": a.get("arg", ""), "result": r})
        lines = []
        for x in results:
            rr = x["result"] or {}
            lines.append("%s → %s" % (x["cmd"],
                                      rr.get("message") or rr.get("error")
                                      or ("完成" if rr.get("ok") else "失败")))
        out["actions"] = results
        raw = (clean + "\n\n" if clean else "") + "\n".join(lines)

        # 把执行结果回喂模型，让它用人话说一句（和面板里的行为保持一致）。
        # 失败就退回原始结果，绝不能因为总结失败而不给结果。
        try:
            follow = [
                {"role": "user", "content": text},
                {"role": "assistant", "content": clean or "（开始执行）"},
                {"role": "user", "content": "【掌机执行结果】\n"
                 + json.dumps(results, ensure_ascii=False)[:3000]
                 + "\n请用中文简短汇报（3~6 行），不要再输出 <<ACTION>>。"},
            ]
            res2 = m.chat_sync(follow)
            if res2.get("ok"):
                c2 = (res2.get("content") or "").strip()
                # 万一它又带动作标记，抹掉
                c2 = _ACTION_RE.sub("", c2).strip()
                if c2:
                    out["content"] = c2
                    return out
        except Exception:  # noqa: BLE001
            pass
        out["content"] = raw
    return out


def _etag(payload):
    """内容指纹：crc32 足够（同机自用，不需要抗碰撞）。"""
    import binascii
    return "%08x" % (binascii.crc32(payload.encode("utf-8")) & 0xFFFFFFFF)


def chat_history(limit=60):
    """读插件端记录的对话（同一份 chat.jsonl），返回时间正序的最近 limit 条。

    和面板里的「对话记录」完全一致：数据源相同、顺序相同，
    只是把模型偶尔漏出来的 <<ACTION ...>> 标记抹掉，免得手机上看到乱码。
    """
    try:
        limit = max(1, min(int(limit or 60), 200))
    except (TypeError, ValueError):
        limit = 60
    if not CHAT_LOG.is_file():
        return []
    try:
        lines = CHAT_LOG.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-limit:]:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        role = str(rec.get("role") or "")
        if role not in ("user", "assistant"):
            continue
        text = _ACTION_RE.sub("", str(rec.get("text") or "")).strip()
        if not text:
            continue
        out.append({"t": int(rec.get("t") or 0), "role": role, "text": text})
    return out


def safe_name(name):
    name = os.path.basename(str(name or "file"))
    name = re.sub(r"[\\/:*?\"<>|\r\n\t]", "_", name).strip()
    return name[:120] or "file"


def save_item(text, files):
    ts = time.strftime("%Y%m%d-%H%M%S")
    d = INBOX / ts
    n = 1
    while d.exists():
        d = INBOX / ("%s-%d" % (ts, n))
        n += 1
    d.mkdir(parents=True, exist_ok=True)
    if text:
        (d / "message.txt").write_text(text, encoding="utf-8")
    saved = []
    for f in files or []:
        name = safe_name(f.get("name"))
        raw = base64.b64decode(f.get("data") or "")
        if len(raw) > MAX_FILE:
            raise ValueError("%s 超过 %dMB" % (name, MAX_FILE // (1024 * 1024)))
        (d / name).write_bytes(raw)
        saved.append(name)
    meta = {"id": d.name, "dir": str(d), "text": text, "files": saved,
            "ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(d.stat().st_mtime)),
            "acked": False}
    (d / "item.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def list_items():
    out = []
    if not INBOX.is_dir():
        return out
    for d in sorted((p for p in INBOX.iterdir() if p.is_dir()), reverse=True)[:200]:
        f = d / "item.json"
        if not f.is_file():
            continue
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if m.get("acked"):
            continue
        out.append(m)
    return out


# ---------------------------------------------------------------- HTTP
def read_request():
    line = sys.stdin.buffer.readline().decode("latin-1").strip()
    if not line:
        return None
    parts = line.split()
    method = parts[0] if parts else "GET"
    target = parts[1] if len(parts) > 1 else "/"
    headers = {}
    while True:
        h = sys.stdin.buffer.readline().decode("latin-1")
        if not h or h in ("\r\n", "\n"):
            break
        k, _, v = h.partition(":")
        headers[k.strip().lower()] = v.strip()
    body = b""
    try:
        n = int(headers.get("content-length") or 0)
    except ValueError:
        n = 0
    if n:
        if n > MAX_BODY:
            return method, target, headers, b"__TOO_LARGE__"
        body = sys.stdin.buffer.read(n)
    return method, target, headers, body


def send(code, ctype, payload, extra=""):
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    out = sys.stdout.buffer
    reason = {200: "OK", 302: "Found", 400: "Bad Request", 403: "Forbidden",
              404: "Not Found", 413: "Payload Too Large", 500: "Internal Server Error"}.get(code, "OK")
    out.write(("HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n"
               "Cache-Control: no-store\r\nConnection: close\r\n%s\r\n"
               % (code, reason, ctype, len(payload), extra)).encode("latin-1"))
    out.write(payload)
    out.flush()


def j(payload, code=200):
    send(code, "application/json; charset=utf-8",
         json.dumps(payload, ensure_ascii=False))


def main():
    req = read_request()
    if not req:
        return
    method, target, headers, body = req
    u = urllib.parse.urlparse(target)
    parts = [p for p in u.path.split("/") if p]
    ok_token = len(parts) >= 2 and parts[0] == "i" and parts[1] == TOKEN

    if u.path.endswith("/wake"):
        import socket
        import subprocess as _sp
        ok = False
        try:
            with socket.create_connection(("127.0.0.1", 8791), timeout=1):
                ok = True
        except OSError:
            try:
                _env = dict(os.environ)
                _env["XDG_RUNTIME_DIR"] = "/run/user/%d" % os.getuid()
                _sp.Popen(["systemctl", "--user", "start", "wb-upload"],
                          env=_env, stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
                for _ in range(20):
                    time.sleep(0.2)
                    try:
                        with socket.create_connection(("127.0.0.1", 8791), timeout=1):
                            ok = True
                            break
                    except OSError:
                        continue
            except Exception:
                ok = False
        j({"ok": ok})
        return

    if u.path == "/healthz":
        j({"ok": True, "ip": IP, "port": PORT, "url": BASE_URL})
        return

    if u.path in ("", "/"):
        send(302, "text/plain", b"", "Location: %s\r\n" % BASE_URL)
        return

    if u.path.endswith("/qr.png"):
        p = INBOX / ".qr.png"
        need = True
        if p.is_file():
            try:
                need = (time.time() - p.stat().st_mtime) > 3600
            except OSError:
                need = True
        if need:
            try:
                try:
                    import qrcode
                except ModuleNotFoundError:
                    # 本文件用 python3 -S 启动，site-packages 默认不加载
                    import site
                    site.main()
                    import qrcode
                INBOX.mkdir(parents=True, exist_ok=True)
                qrcode.make(BASE_URL, box_size=10, border=3).save(str(p))
            except Exception as e:  # noqa: BLE001
                j({"ok": False, "error": "二维码生成失败：%s" % e}, 500)
                return
        send(200, "image/png", p.read_bytes())
        return

    if not ok_token:
        send(404, "text/html; charset=utf-8",
             NOT_FOUND_PAGE)
        return

    if len(parts) == 2:
        send(200, "text/html; charset=utf-8", PAGE.replace("%%TOKEN%%", json.dumps(TOKEN)))
        return

    action = parts[2]
    if action == "items":
        j({"ok": True, "items": list_items()})
        return

    if action == "history":
        q = urllib.parse.parse_qs(u.query)
        limit = (q.get("limit") or ["60"])[0]
        items = chat_history(limit)
        payload = json.dumps({"ok": True, "items": items, "count": len(items)},
                             ensure_ascii=False)
        # 手机上每轮都要拉一次，内容没变就回 304：省流量也省电
        etag = '"%s"' % _etag(payload)
        if (headers.get("if-none-match") or "").strip() == etag:
            send(304, "application/json; charset=utf-8", b"",
                 "ETag: %s\r\n" % etag)
            return
        send(200, "application/json; charset=utf-8", payload, "ETag: %s\r\n" % etag)
        return

    if action == "chat" and method == "POST":
        try:
            data = json.loads((body or b"{}").decode("utf-8", "replace"))
        except ValueError:
            j({"ok": False, "error": "请求体不是 JSON"}, 400)
            return
        j(plugin_chat(data.get("text") or ""))
        return

    if action == "decky":
        # 维护面板一次拿全：状态 + 可回滚版本
        inst = get_installer()
        if inst is None:
            j({"ok": False, "error": "installer 未加载：%s" % _INSTALLER_ERR}, 500)
            return
        st = inst.exec_host("decky-status", "")
        vs = inst.exec_host("decky-versions", "")
        guard = {}
        _dtm = get_decky_tools()
        if _dtm is not None:
            try:
                guard = _dtm.guard_status()
            except Exception as exc:  # noqa: BLE001
                guard = {"ok": False, "error": str(exc)}
        else:
            guard = {"ok": False, "error": "decky_tools 未加载：%s" % _DT_ERR}
        j({"ok": True, "status": st, "versions": vs, "guard": guard})
        return

    if action == "exec":
        inst = get_installer()
        if inst is None:
            j({"ok": False, "error": "installer 未加载：%s" % _INSTALLER_ERR}, 500)
            return
        q = urllib.parse.parse_qs(u.query)
        cmd = (q.get("cmd") or [""])[0]
        arg = (q.get("arg") or [""])[0]
        res = inst.exec_host(cmd, arg)
        # 需要异步执行的 install 指令：立刻派生 install_cli
        if res.get("ok") and cmd == "install" and res.get("dir"):
            try:
                import subprocess as _sp
                STATE.mkdir(parents=True, exist_ok=True)
                _sp.Popen([sys.executable, str(Path(__file__).with_name("install_cli.py")),
                           res["dir"], str(STATE / ("install-manual.log"))],
                          stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
                          start_new_session=True, close_fds=True)
            except Exception as e:  # noqa: BLE001
                res = {"ok": False, "error": "派生安装失败：%r" % e}
        j(res)
        return

    if action == "jobs":
        inst = get_installer()
        if inst is None:
            j({"ok": False, "error": "installer 未加载：%s" % _INSTALLER_ERR}, 500)
            return
        j({"ok": True, "jobs": inst.list_jobs(20)})
        return

    if action == "rollback":
        inst = get_installer()
        if inst is None:
            j({"ok": False, "error": "installer 未加载"}, 500)
            return
        q = urllib.parse.parse_qs(u.query)
        jid = safe_name((q.get("id") or [""])[0])
        j(inst.rollback(jid))
        return

    if action == "ack":
        q = urllib.parse.parse_qs(u.query)
        iid = safe_name((q.get("id") or [""])[0])
        f = INBOX / iid / "item.json"
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
            m["acked"] = True
            f.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
            j({"ok": True})
        except Exception:  # noqa: BLE001
            j({"ok": False, "error": "no such item"}, 404)
        return

    if action == "send" and method == "POST":
        if body == b"__TOO_LARGE__":
            j({"ok": False, "error": "内容过大"}, 413)
            return
        try:
            data = json.loads(body.decode("utf-8") or "{}")
            meta = save_item(str(data.get("text") or "").strip(), data.get("files") or [])
        except Exception as e:  # noqa: BLE001
            j({"ok": False, "error": str(e)[:200]}, 400)
            return
        started = 0
        inst = get_installer()
        if inst is not None and meta["files"]:
            try:
                import subprocess as _sp
                STATE.mkdir(parents=True, exist_ok=True)
                log = STATE / ("install-%s.log" % meta["id"])
                _sp.Popen([sys.executable, str(Path(__file__).with_name("install_cli.py")),
                           meta["dir"], str(log)],
                          stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
                          start_new_session=True, close_fds=True)
                started = 1
            except Exception as e:  # noqa: BLE001
                (STATE / ("install-%s.err" % meta["id"])).write_text(repr(e), encoding="utf-8")
        j({"ok": True, "id": meta["id"], "files": len(meta["files"]), "install": bool(started)})
        return

    j({"ok": False, "error": "not found"}, 404)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        pass
