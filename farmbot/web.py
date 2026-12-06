"""Optional: a read-only page in a browser with what the farms are doing.

Off until turned on (Advanced → App → Dashboard in a browser). It only
shows: each farm's status, today's attacks and loot, the accounts side by
side and the latest attacks. Nothing on it starts, stops or changes
anything, and it never shows the alert addresses, tokens or the log.

It answers on this PC only (127.0.0.1), unless "Open from other devices" is
on: then other devices on the network reach it too, and each request must
carry the access token (``?token=...``) set in ``web.token``.
"""

from __future__ import annotations

import hmac
import html
import json
import logging
import secrets
import socket
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

log = logging.getLogger(__name__)

REFRESH = 30  # seconds between the page's own reloads


def new_token() -> str:
    """A new random access token (for ``web.token``)."""
    return secrets.token_urlsafe(16)


def lan_address() -> str:
    """This PC's address on the network (127.0.0.1 if it has none). The UDP
    "connect" sends nothing: it only picks the network card a packet would use."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def address(port: int, lan: bool, token: str) -> str:
    """The page's address, as typed into a browser."""
    if lan:
        return f"http://{lan_address()}:{port}/?token={token}"
    return f"http://127.0.0.1:{port}/"


def _cell(value) -> str:
    return "—" if value is None or value == "" else html.escape(str(value))


def _short_num(value: int | float | None) -> str:
    if value is None:
        return "—"
    n = float(value)
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if abs(n) >= 10_000:
        return f"{n / 1_000:.0f}k"
    if abs(n) >= 1_000:
        return f"{n / 1_000:.1f}k"
    return f"{round(n):,}"


def _state_kind(state: str | None) -> str:
    s = (state or "").strip().lower()
    if any(w in s for w in ("error", "fail", "crash", "stop", "offline", "need")):
        return "bad"
    if any(w in s for w in ("pause", "wait", "queue", "sleep", "idle", "switch")):
        return "warn"
    if any(w in s for w in ("run", "attack", "farm", "collect", "search", "train", "donate", "active", "build", "start")):
        return "ok"
    return "muted"


def _table(headers: list[str], rows: list[list], *, table_id: str = "", body_id: str = "",
           row_attrs: list[str] | None = None) -> str:
    head = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    body_parts = []
    for idx, row in enumerate(rows):
        attrs = row_attrs[idx] if row_attrs and idx < len(row_attrs) else ""
        body_parts.append(f"<tr{attrs}>" + "".join(f"<td>{_cell(v)}</td>" for v in row) + "</tr>")
    tid = f" id='{html.escape(table_id)}'" if table_id else ""
    bid = f" id='{html.escape(body_id)}'" if body_id else ""
    return f"<table{tid}><thead><tr>{head}</tr></thead><tbody{bid}>{''.join(body_parts)}</tbody></table>"


def _efficiency_strip(summary: dict | None) -> str:
    if not isinstance(summary, dict) or not summary.get("attacks"):
        return ""
    dmg = "—" if summary.get("avg_damage") is None else f"{summary['avg_damage']:.0f}%"
    srch = "—" if summary.get("avg_searches") is None else f"{summary['avg_searches']:.1f}"
    avg_loot = (
        f"{_short_num(summary.get('avg_gold'))} G · "
        f"{_short_num(summary.get('avg_elixir'))} E · "
        f"{_short_num(summary.get('avg_dark'))} D"
    )
    per_search = (
        f"{_short_num(summary.get('gold_per_search'))} G · "
        f"{_short_num(summary.get('elixir_per_search'))} E · "
        f"{_short_num(summary.get('dark_per_search'))} D"
    )
    cards = [
        ("Avg damage", dmg),
        ("Avg searched", srch),
        ("Avg loot / attack", avg_loot),
        ("Loot / search", per_search),
    ]
    inner = "".join(
        f"<div class='mini'><div class='label'>{html.escape(k)}</div>"
        f"<div class='mini-val'>{html.escape(v)}</div></div>"
        for k, v in cards
    )
    return f"<div id='summary-strip' class='strip'>{inner}</div>"


def _daily_svg(daily: list[dict] | None) -> str:
    if not daily:
        return ""
    w, h = 640, 200
    left, right, top, bottom = 46, 16, 28, 34
    plot_w = w - left - right
    plot_h = h - top - bottom
    max_ge = max(max(int(d.get("gold", 0) or 0), int(d.get("elixir", 0) or 0)) for d in daily)
    scale = max(max_ge, 1)
    n = len(daily)
    step = plot_w / max(n, 1)
    bar_w = max(8.0, min(22.0, step * 0.3))
    gap = 3.0

    svg_parts = [
        f"<svg viewBox='0 0 {w} {h}' class='chart' role='img' aria-label='Daily loot and attacks'>",
    ]
    for frac in (0.0, 0.5, 1.0):
        y = top + plot_h * (1.0 - frac)
        val = _short_num(round(scale * frac)) if max_ge > 0 else ("0" if frac == 0 else "")
        svg_parts.append(
            f"<line x1='{left}' y1='{y:.1f}' x2='{w - right}' y2='{y:.1f}' class='gridline'/>"
            f"<text x='{left - 6}' y='{y + 4:.1f}' text-anchor='end' class='axis'>{html.escape(val)}</text>"
        )

    for i, d in enumerate(daily):
        cx = left + step * (i + 0.5)
        gold = int(d.get("gold", 0) or 0)
        elixir = int(d.get("elixir", 0) or 0)
        dark = int(d.get("dark", 0) or 0)
        attacks = int(d.get("attacks", 0) or 0)
        label = str(d.get("label") or d.get("date") or "")

        gh = (gold / scale) * plot_h if gold > 0 else 0.0
        eh = (elixir / scale) * plot_h if elixir > 0 else 0.0
        gy = top + plot_h - gh
        ey = top + plot_h - eh
        gx = cx - bar_w - gap * 0.5
        ex = cx + gap * 0.5
        tip = f"{label}: {attacks} attacks · Gold {gold:,} · Elixir {elixir:,} · Dark {dark:,}"

        svg_parts.append(
            f"<g><title>{html.escape(tip)}</title>"
            f"<rect x='{gx:.1f}' y='{gy:.1f}' width='{bar_w:.1f}' height='{gh:.1f}' rx='3' class='bar-gold'/>"
            f"<rect x='{ex:.1f}' y='{ey:.1f}' width='{bar_w:.1f}' height='{eh:.1f}' rx='3' class='bar-elixir'/>"
            f"<text x='{cx:.1f}' y='{top - 8}' text-anchor='middle' class='count'>{attacks}</text>"
            f"<text x='{cx:.1f}' y='{h - 10}' text-anchor='middle' class='axis'>{html.escape(label)}</text>"
            f"</g>"
        )
    svg_parts.append("</svg>")
    legend = (
        "<div class='legend'>"
        "<span><i class='dot gold'></i>Gold</span>"
        "<span><i class='dot elixir'></i>Elixir</span>"
        "<span class='muted'>Numbers above bars show attack counts</span>"
        "</div>"
    )
    return f"<div id='daily-chart' class='card chart-card'>{''.join(svg_parts)}{legend}</div>"


def _stars_bar(stars: dict | None) -> str:
    if not isinstance(stars, dict):
        return ""
    counts = []
    for k in (3, 2, 1, 0):
        v = stars.get(k, stars.get(str(k), 0))
        counts.append((k, int(v or 0)))
    total = sum(c for _, c in counts)
    if total <= 0:
        return ""
    segs = []
    legends = []
    for k, c in counts:
        pct = c * 100.0 / total
        if c > 0:
            segs.append(
                f"<div class='star-seg s{k}' style='width:{pct:.2f}%' title='{k}★: {c} ({pct:.0f}%)'></div>"
            )
        legends.append(
            f"<span><i class='dot s{k}'></i>{k}★: <strong>{c}</strong> ({pct:.0f}%)</span>"
        )
    return (
        "<div id='stars-bar' class='card'>"
        f"<div class='star-track'>{''.join(segs)}</div>"
        f"<div class='legend'>{''.join(legends)}</div>"
        "</div>"
    )


def _farms_html(farms: list[dict]) -> str:
    if not farms:
        return "<div class='muted'>No farm open</div>"
    cards = []
    for f in farms:
        state = f.get("state")
        kind = _state_kind(state)
        acct = " · " + html.escape(str(f["account"])) if f.get("account") else ""
        cards.append(
            f"<div class='card'><div class='label'>Farm {html.escape(str(f['farm']))}{acct}</div>"
            f"<div class='big'><span class='pill pill-{kind}'>{_cell(state)}</span></div>"
            f"<div>{_cell(f.get('headline'))}</div>"
            f"<div class='muted'>{html.escape(str(f.get('detail') or ''))}</div></div>"
        )
    return "".join(cards)


def _tiles_html(tiles: list) -> str:
    return "".join(
        f"<div class='card'><div class='label'>{html.escape(str(label))}</div><div class='big'>{_cell(value)}</div>"
        f"<div class='muted'>{html.escape(str(note or ''))}</div></div>"
        for label, value, note in tiles
    )


def _recent_section(recent: list[dict]) -> str:
    if not recent:
        return ""
    acct_names = sorted({str(r.get("account") or "") for r in recent if r.get("account")})
    opts = ["<option value=''>All accounts</option>"] + [
        f"<option value='{html.escape(a)}'>{html.escape(a)}</option>" for a in acct_names
    ]
    toolbar = (
        "<div class='toolbar'>"
        f"<select id='recent-account' aria-label='Filter by account'>{''.join(opts)}</select>"
        "<input id='recent-search' type='search' placeholder='Filter attacks…' aria-label='Filter attacks'>"
        "</div>"
    )
    row_attrs = [f" data-account='{html.escape(str(r.get('account') or ''))}'" for r in recent]
    table = _table(
        ["Time", "Account", "Gold", "Elixir", "Dark", "Stars"],
        [[r["time"], r["account"], r["gold"], r["elixir"], r["dark"], r["stars"]] for r in recent],
        table_id="recent-table",
        body_id="recent-body",
        row_attrs=row_attrs,
    )
    return f"<section id='recent-sec'><h2>Latest attacks</h2>{toolbar}<div class='scroll'>{table}</div></section>"


_SCRIPT = """<script>(function(){
var REFRESH=__REFRESH__,sec=REFRESH,paused=false;
var cd=document.getElementById('countdown'),st=document.getElementById('refresh-status');
var btnNow=document.getElementById('refresh-now'),btnPause=document.getElementById('toggle-pause');
var sel=document.getElementById('recent-account'),q=document.getElementById('recent-search');
var token=(new URLSearchParams(window.location.search)).get('token')||'';

function shortNum(v){
  if(v===null||v===undefined)return '—';
  var n=Number(v);
  if(Math.abs(n)>=1e6)return (n/1e6).toFixed(2)+'M';
  if(Math.abs(n)>=1e4)return Math.round(n/1e3)+'k';
  if(Math.abs(n)>=1e3)return (n/1e3).toFixed(1)+'k';
  return Math.round(n).toLocaleString();
}
function cell(v){return (v===null||v===undefined||v==='')?'—':String(v);}
function stateKind(s){
  s=(s||'').toLowerCase();
  if(/error|fail|crash|stop|offline|need/.test(s))return 'bad';
  if(/pause|wait|queue|sleep|idle|switch/.test(s))return 'warn';
  if(/run|attack|farm|collect|search|train|donate|active|build|start/.test(s))return 'ok';
  return 'muted';
}
function el(tag,cls,txt){
  var node=document.createElement(tag);
  if(cls)node.className=cls;
  if(txt!==undefined&&txt!==null)node.textContent=txt;
  return node;
}
function applyFilter(){
  var body=document.getElementById('recent-body');
  if(!body)return;
  var acct=sel?sel.value:'',term=(q?q.value:'').trim().toLowerCase();
  var rows=body.querySelectorAll('tr');
  for(var i=0;i<rows.length;i++){
    var r=rows[i],ra=r.getAttribute('data-account')||'';
    var okA=!acct||ra===acct;
    var okQ=!term||(r.textContent||'').toLowerCase().indexOf(term)!==-1;
    r.style.display=(okA&&okQ)?'':'none';
  }
}
if(sel)sel.addEventListener('change',applyFilter);
if(q)q.addEventListener('input',applyFilter);

function renderFarms(farms){
  var g=document.getElementById('farms-grid');if(!g)return;
  if(!farms||!farms.length){g.replaceChildren(el('div','muted','No farm open'));return;}
  var frag=document.createDocumentFragment();
  farms.forEach(function(f){
    var card=el('div','card');
    card.appendChild(el('div','label','Farm '+f.farm+(f.account?' · '+f.account:'')));
    var big=el('div','big');
    big.appendChild(el('span','pill pill-'+stateKind(f.state),cell(f.state)));
    card.appendChild(big);
    card.appendChild(el('div','',cell(f.headline)));
    card.appendChild(el('div','muted',f.detail||''));
    frag.appendChild(card);
  });
  g.replaceChildren(frag);
}
function renderTiles(tiles){
  var host=document.getElementById('tiles-host');if(!host)return;
  if(!tiles||!tiles.length){host.replaceChildren();return;}
  var sec=document.createElement('section');
  sec.appendChild(el('h2','','Attacks'));
  var g=el('div','grid');g.id='tiles-grid';
  tiles.forEach(function(t){
    var card=el('div','card');
    card.appendChild(el('div','label',String(t[0]||'')));
    card.appendChild(el('div','big',cell(t[1])));
    card.appendChild(el('div','muted',String(t[2]||'')));
    g.appendChild(card);
  });
  sec.appendChild(g);
  host.replaceChildren(sec);
}
function renderSummary(s){
  var host=document.getElementById('summary-host');if(!host)return;
  if(!s||!s.attacks){host.replaceChildren();return;}
  var strip=el('div','strip');strip.id='summary-strip';
  var items=[
    ['Avg damage',s.avg_damage==null?'—':Math.round(s.avg_damage)+'%'],
    ['Avg searched',s.avg_searches==null?'—':Number(s.avg_searches).toFixed(1)],
    ['Avg loot / attack',shortNum(s.avg_gold)+' G · '+shortNum(s.avg_elixir)+' E · '+shortNum(s.avg_dark)+' D'],
    ['Loot / search',shortNum(s.gold_per_search)+' G · '+shortNum(s.elixir_per_search)+' E · '+shortNum(s.dark_per_search)+' D']
  ];
  items.forEach(function(it){
    var m=el('div','mini');
    m.appendChild(el('div','label',it[0]));
    m.appendChild(el('div','mini-val',it[1]));
    strip.appendChild(m);
  });
  host.replaceChildren(strip);
}
function ensureTrends(){
  var th=document.getElementById('trends-host');if(!th)return null;
  var dh=document.getElementById('daily-host'),sh=document.getElementById('stars-host');
  if(!dh||!sh){
    var sec=document.createElement('section');
    sec.appendChild(el('h2','','Trends (last 7 days)'));
    dh=el('div','');dh.id='daily-host';
    sh=el('div','');sh.id='stars-host';sh.style.marginTop='12px';
    sec.appendChild(dh);sec.appendChild(sh);
    th.replaceChildren(sec);
  }
  return {th:th,dh:dh,sh:sh};
}
function renderRecent(recent){
  var host=document.getElementById('recent-host');if(!host)return;
  if(!recent||!recent.length){host.replaceChildren();return;}
  var body=document.getElementById('recent-body');
  if(!body){
    var sec=document.createElement('section');sec.id='recent-sec';
    sec.appendChild(el('h2','','Latest attacks'));
    var tb=el('div','toolbar');
    sel=document.createElement('select');sel.id='recent-account';sel.setAttribute('aria-label','Filter by account');
    q=document.createElement('input');q.id='recent-search';q.type='search';q.placeholder='Filter attacks…';q.setAttribute('aria-label','Filter attacks');
    sel.addEventListener('change',applyFilter);
    q.addEventListener('input',applyFilter);
    tb.appendChild(sel);tb.appendChild(q);sec.appendChild(tb);
    var sc=el('div','scroll'),tbl=document.createElement('table');tbl.id='recent-table';
    var thead=document.createElement('thead'),hr=document.createElement('tr');
    ['Time','Account','Gold','Elixir','Dark','Stars'].forEach(function(h){hr.appendChild(el('th','',h));});
    thead.appendChild(hr);tbl.appendChild(thead);
    body=document.createElement('tbody');body.id='recent-body';tbl.appendChild(body);
    sc.appendChild(tbl);sec.appendChild(sc);host.replaceChildren(sec);
  }
  if(sel){
    var prev=sel.value,seen={},accts=[];
    recent.forEach(function(r){if(r.account&&!seen[r.account]){seen[r.account]=1;accts.push(r.account);}});
    accts.sort();
    var ofrag=document.createDocumentFragment();
    var all=el('option','','All accounts');all.value='';ofrag.appendChild(all);
    accts.forEach(function(a){var o=el('option','',a);o.value=a;ofrag.appendChild(o);});
    sel.replaceChildren(ofrag);
    sel.value=seen[prev]?prev:'';
  }
  var frag=document.createDocumentFragment();
  recent.forEach(function(r){
    var tr=document.createElement('tr');
    tr.setAttribute('data-account',r.account||'');
    [r.time,r.account,r.gold,r.elixir,r.dark,r.stars].forEach(function(v){
      tr.appendChild(el('td','',cell(v)));
    });
    frag.appendChild(tr);
  });
  body.replaceChildren(frag);
  applyFilter();
}
function renderAccounts(accounts){
  var host=document.getElementById('accounts-host');if(!host)return;
  if(!accounts||accounts.length<2){host.replaceChildren();return;}
  var sec=document.createElement('section');
  sec.appendChild(el('h2','','Accounts side by side (last 7 days)'));
  var scroll=el('div','scroll');
  var tbl=document.createElement('table');
  var thead=document.createElement('thead'),hr=document.createElement('tr');
  ['Account','Attacks','Won','Stars','Damage','Searched','Gold + elixir/h','Dark/h'].forEach(function(h){hr.appendChild(el('th','',h));});
  thead.appendChild(hr);tbl.appendChild(thead);
  var tb=document.createElement('tbody');
  accounts.forEach(function(a){
    var tr=document.createElement('tr');
    [a.account,a.attacks,a.won,a.stars,a.damage,a.searches,a.per_hour,a.dark_per_hour].forEach(function(v){tr.appendChild(el('td','',cell(v)));});
    tb.appendChild(tr);
  });
  tbl.appendChild(tb);scroll.appendChild(tbl);sec.appendChild(scroll);
  host.replaceChildren(sec);
}
function svgEl(tag,attrs){
  var n=document.createElementNS('http://www.w3.org/2000/svg',tag);
  for(var k in attrs)n.setAttribute(k,String(attrs[k]));
  return n;
}
function buildDailyCard(daily){
  var w=640,h=200,left=46,right=16,top=28,bottom=34,pw=w-left-right,ph=h-top-bottom;
  var maxGE=0;
  daily.forEach(function(d){maxGE=Math.max(maxGE,Number(d.gold||0),Number(d.elixir||0));});
  var scale=Math.max(maxGE,1),n=daily.length,step=pw/Math.max(n,1),bw=Math.max(8,Math.min(22,step*0.3)),gap=3;
  var svg=svgEl('svg',{viewBox:'0 0 '+w+' '+h,'class':'chart',role:'img','aria-label':'Daily loot and attacks'});
  [0,0.5,1].forEach(function(f){
    var y=top+ph*(1-f),val=maxGE>0?shortNum(Math.round(scale*f)):(f===0?'0':'');
    svg.appendChild(svgEl('line',{x1:left,y1:y.toFixed(1),x2:w-right,y2:y.toFixed(1),'class':'gridline'}));
    var tx=svgEl('text',{x:left-6,y:(y+4).toFixed(1),'text-anchor':'end','class':'axis'});tx.textContent=val;svg.appendChild(tx);
  });
  daily.forEach(function(d,i){
    var cx=left+step*(i+0.5),g=Number(d.gold||0),e=Number(d.elixir||0),dk=Number(d.dark||0),atk=Number(d.attacks||0),lbl=String(d.label||d.date||'');
    var gh=g>0?(g/scale)*ph:0,eh=e>0?(e/scale)*ph:0,gx=cx-bw-gap*0.5,ex=cx+gap*0.5;
    var grp=svgEl('g',{}),ti=svgEl('title',{});
    ti.textContent=lbl+': '+atk+' attacks · Gold '+g.toLocaleString()+' · Elixir '+e.toLocaleString()+' · Dark '+dk.toLocaleString();
    grp.appendChild(ti);
    grp.appendChild(svgEl('rect',{x:gx.toFixed(1),y:(top+ph-gh).toFixed(1),width:bw.toFixed(1),height:gh.toFixed(1),rx:3,'class':'bar-gold'}));
    grp.appendChild(svgEl('rect',{x:ex.toFixed(1),y:(top+ph-eh).toFixed(1),width:bw.toFixed(1),height:eh.toFixed(1),rx:3,'class':'bar-elixir'}));
    var t1=svgEl('text',{x:cx.toFixed(1),y:top-8,'text-anchor':'middle','class':'count'});t1.textContent=String(atk);grp.appendChild(t1);
    var t2=svgEl('text',{x:cx.toFixed(1),y:h-10,'text-anchor':'middle','class':'axis'});t2.textContent=lbl;grp.appendChild(t2);
    svg.appendChild(grp);
  });
  var card=el('div','card chart-card');card.id='daily-chart';card.appendChild(svg);
  var leg=el('div','legend');
  [['gold','Gold'],['elixir','Elixir']].forEach(function(it){
    var sp=document.createElement('span');sp.appendChild(el('i','dot '+it[0]));sp.appendChild(document.createTextNode(it[1]));leg.appendChild(sp);
  });
  leg.appendChild(el('span','muted','Numbers above bars show attack counts'));
  card.appendChild(leg);
  return card;
}
function buildStarsCard(stars){
  var keys=[3,2,1,0],tot=0;
  keys.forEach(function(k){tot+=Number(stars[k]!=null?stars[k]:(stars[String(k)]||0));});
  if(tot<=0)return null;
  var card=el('div','card');card.id='stars-bar';
  var tr=el('div','star-track'),leg=el('div','legend');
  keys.forEach(function(k){
    var c=Number(stars[k]!=null?stars[k]:(stars[String(k)]||0)),pct=c*100/tot;
    if(c>0){var seg=el('div','star-seg s'+k);seg.style.width=pct.toFixed(2)+'%';seg.title=k+'★: '+c+' ('+Math.round(pct)+'%)';tr.appendChild(seg);}
    var sp=document.createElement('span'),dot=el('i','dot s'+k),b=el('strong','',String(c));
    sp.appendChild(dot);sp.appendChild(document.createTextNode(k+'★: '));sp.appendChild(b);sp.appendChild(document.createTextNode(' ('+Math.round(pct)+'%)'));
    leg.appendChild(sp);
  });
  card.appendChild(tr);card.appendChild(leg);
  return card;
}
function renderTrends(daily,stars){
  var hasDaily=Boolean(daily&&daily.length);
  var starsCard=stars?buildStarsCard(stars):null;
  if(!hasDaily&&!starsCard){var th=document.getElementById('trends-host');if(th)th.replaceChildren();return;}
  var hosts=ensureTrends();if(!hosts)return;
  hosts.dh.replaceChildren(hasDaily?buildDailyCard(daily):document.createTextNode(''));
  hosts.sh.replaceChildren(starsCard?starsCard:document.createTextNode(''));
}

function showCountdown(){
  if(!st)return;
  st.textContent='auto-refresh in ';
  cd=document.createElement('span');cd.id='countdown';cd.textContent=String(sec);
  st.appendChild(cd);st.appendChild(document.createTextNode('s'));
}

function pull(){
  var y=window.scrollY;
  var opts={cache:'no-store'};
  if(token)opts.headers={'X-COCFARM-Token':token};
  fetch('/api',opts).then(function(r){
    if(!r.ok)throw new Error('HTTP '+r.status);
    return r.json();
  }).then(function(snap){
    var up=document.getElementById('updated-at');if(up)up.textContent=snap.updated||'';
    renderFarms(snap.farms);
    renderTiles(snap.tiles);
    renderSummary(snap.summary);
    renderTrends(snap.daily,snap.stars);
    renderAccounts(snap.accounts);
    renderRecent(snap.recent);
    sec=REFRESH;
    if(!paused)showCountdown();
    window.scrollTo(0,y);
  }).catch(function(){
    if(st)st.textContent='offline — retrying';
  });
}

if(btnNow)btnNow.addEventListener('click',function(){pull();});
if(btnPause)btnPause.addEventListener('click',function(){
  paused=!paused;
  btnPause.textContent=paused?'Resume':'Pause';
  if(st){
    if(paused){st.textContent='paused';}
    else{showCountdown();}
  }
});
setInterval(function(){
  if(paused)return;
  sec-=1;
  if(sec<=0){sec=REFRESH;pull();}
  else if(cd){cd.textContent=String(sec);}
},1000);
})();</script>"""


def render(snap: dict) -> str:
    """The page for ``snap`` (see :meth:`Dashboard.snapshot`'s keys)."""
    farms = _farms_html(snap.get("farms", []))
    tiles = _tiles_html(snap.get("tiles", []))
    tiles_section = f"<section><h2>Attacks</h2><div id='tiles-grid' class='grid'>{tiles}</div></section>" if tiles else ""
    summary_html = _efficiency_strip(snap.get("summary"))
    daily_html = _daily_svg(snap.get("daily"))
    stars_html = _stars_bar(snap.get("stars"))
    accounts = snap.get("accounts", [])
    recent = snap.get("recent", [])
    accounts_html = ""
    if len(accounts) >= 2:
        accounts_html = (
            "<section><h2>Accounts side by side (last 7 days)</h2><div class='scroll'>"
            + _table(
                ["Account", "Attacks", "Won", "Stars", "Damage", "Searched", "Gold + elixir/h", "Dark/h"],
                [[a["account"], a["attacks"], a["won"], a["stars"], a["damage"], a["searches"], a["per_hour"],
                  a["dark_per_hour"]] for a in accounts],
            )
            + "</div></section>"
        )
    trends_section = ""
    if daily_html or stars_html:
        trends_section = (
            f"<section><h2>Trends (last 7 days)</h2><div id='daily-host'>{daily_html}</div>"
            f"<div id='stars-host' style='margin-top:12px'>{stars_html}</div></section>"
        )
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        f"<noscript><meta http-equiv='refresh' content='{REFRESH}'></noscript><title>COCFARM</title><style>",
        ":root{color-scheme:light dark;--bg:#f4f4f5;--card:#fff;--line:#e4e4e7;--muted:#71717a;"
        "--ok-bg:#dcfce7;--ok-fg:#166534;--warn-bg:#fef3c7;--warn-fg:#92400e;"
        "--bad-bg:#fee2e2;--bad-fg:#991b1b;--muted-bg:#f4f4f5;--muted-fg:#52525b}",
        "@media(prefers-color-scheme:dark){:root{--bg:#18181b;--card:#232327;--line:#34343a;--muted:#a1a1aa;"
        "--ok-bg:#14532d;--ok-fg:#bbf7d0;--warn-bg:#78350f;--warn-fg:#fde68a;"
        "--bad-bg:#7f1d1d;--bad-fg:#fecaca;--muted-bg:#27272a;--muted-fg:#d4d4d8}}",
        "body{margin:0;padding:16px;font:15px/1.4 system-ui,'Segoe UI',sans-serif;background:var(--bg)}",
        "h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:24px 0 8px}",
        ".topbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between}",
        ".controls{display:flex;gap:8px;align-items:center}",
        ".btn,select,input[type=search]{font:inherit;font-size:13px;padding:5px 10px;border-radius:8px;"
        "border:1px solid var(--line);background:var(--card);color:inherit}",
        ".btn{cursor:pointer}.toolbar{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:8px}",
        ".grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fill,minmax(200px,1fr))}",
        ".strip{display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));margin-top:12px}",
        ".card,.mini{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px}",
        ".mini{padding:10px 12px}.mini-val{font-size:15px;font-weight:600;margin-top:2px}",
        ".label,.muted{color:var(--muted);font-size:13px}.big{font-size:22px;font-weight:600;margin:4px 0}",
        ".pill{display:inline-block;padding:2px 10px;border-radius:999px;font-size:15px;font-weight:600}",
        ".pill-ok{background:var(--ok-bg);color:var(--ok-fg)}.pill-warn{background:var(--warn-bg);color:var(--warn-fg)}",
        ".pill-bad{background:var(--bad-bg);color:var(--bad-fg)}.pill-muted{background:var(--muted-bg);color:var(--muted-fg)}",
        ".chart-card{padding:12px 14px}.chart{width:100%;height:auto;max-height:220px;display:block}",
        ".gridline{stroke:var(--line);stroke-width:1}.axis{fill:var(--muted);font-size:11px}",
        ".count{fill:var(--muted);font-size:11px;font-weight:600}",
        ".bar-gold{fill:#eab308}.bar-elixir{fill:#ec4899}",
        ".legend{display:flex;flex-wrap:wrap;gap:14px;align-items:center;margin-top:8px;font-size:13px}",
        ".dot{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px;vertical-align:middle}",
        ".dot.gold{background:#eab308}.dot.elixir{background:#ec4899}",
        ".s3{background:#22c55e}.s2{background:#3b82f6}.s1{background:#f59e0b}.s0{background:#ef4444}",
        ".star-track{display:flex;height:12px;border-radius:999px;overflow:hidden;background:var(--line)}",
        ".star-seg{height:100%}",
        "table{width:100%;border-collapse:collapse;background:var(--card);border-radius:10px;overflow:hidden}",
        "th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}",
        "th:first-child,td:first-child{text-align:left}.scroll{overflow-x:auto}",
        "</style></head><body>",
        "<div class='topbar'><div>",
        f"<h1>COCFARM {html.escape(str(snap.get('version', '')))}</h1>",
        f"<div class='muted'>Updated <span id='updated-at'>{html.escape(str(snap.get('updated', '')))}</span> · "
        f"<span id='refresh-status'>auto-refresh in <span id='countdown'>{REFRESH}</span>s</span> · read only</div>",
        "</div><div class='controls'>"
        "<button type='button' id='refresh-now' class='btn'>Refresh</button>"
        "<button type='button' id='toggle-pause' class='btn'>Pause</button>"
        "</div></div>",
        f"<h2>Farms</h2><div id='farms-grid' class='grid'>{farms}</div>",
        f"<div id='tiles-host'>{tiles_section}</div>",
        f"<div id='summary-host'>{summary_html}</div>",
        f"<div id='trends-host'>{trends_section}</div>",
        f"<div id='accounts-host'>{accounts_html}</div>",
        f"<div id='recent-host'>{_recent_section(recent)}</div>",
        _SCRIPT.replace("__REFRESH__", str(REFRESH)),
        "</body></html>",
    ]
    return "".join(parts)


class Dashboard:
    """The page's server: ``snapshot`` (called on the server's thread: no
    Qt in it) gives what's shown."""

    def __init__(self, snapshot: Callable[[], dict], port: int, lan: bool = False, token: str = "",
                 host: str | None = None):
        if lan and not token:
            raise ValueError("a token is needed to open the page to other devices")
        self.snapshot, self.lan, self.token, self.wanted_port = snapshot, lan, token, port
        dashboard = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code: int, body: bytes, kind: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                    "connect-src 'self'; img-src 'self' data:",
                )
                self.end_headers()
                self.wfile.write(body)

            def _given_token(self, url) -> str:
                query_tok = (parse_qs(url.query).get("token") or [""])[0]
                if query_tok:
                    return query_tok
                hdr_tok = self.headers.get("X-COCFARM-Token", "")
                if hdr_tok:
                    return hdr_tok
                auth = self.headers.get("Authorization", "")
                if auth[:7].lower() == "bearer ":
                    return auth[7:].strip()
                return ""

            def do_GET(self):
                url = urlparse(self.path)
                if dashboard.lan:
                    given = self._given_token(url)
                    if not hmac.compare_digest(given.encode(), dashboard.token.encode()):
                        self._send(403, b"COCFARM: this page needs its access token (see Advanced > App)",
                                   "text/plain; charset=utf-8")
                        return
                if url.path not in ("/", "/api"):
                    self._send(404, b"Not found", "text/plain; charset=utf-8")
                    return
                try:
                    snap = dashboard.snapshot()
                except Exception:
                    log.exception("Dashboard page not made")
                    self._send(500, b"COCFARM couldn't make the page (see its log)", "text/plain; charset=utf-8")
                    return
                if url.path == "/api":
                    self._send(200, json.dumps(snap).encode(), "application/json")
                else:
                    self._send(200, render(snap).encode(), "text/html; charset=utf-8")

        self.server = ThreadingHTTPServer((host or ("0.0.0.0" if lan else "127.0.0.1"), port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, name="dashboard", daemon=True)
        self.thread.start()
        log.info("Dashboard in a browser: %s", address(self.port, lan, "…"))  # (the token kept out of the log)

    def close(self) -> None:
        """Stops the dashboard's server."""
        self.server.shutdown()
        self.server.server_close()
