#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""UI 统一打磨：仅替换四个页面的 <style> 块，功能层(HTML+JS)零改动。
统一：设计 token / 字体栈 / 圆角刻度 / 间距刻度 / 字号层级 / 组件规范。
修复：层级错位、元素重叠、未定义样式、流程箭头被裁剪、媒体查询层叠顺序。"""
import re, pathlib

P = pathlib.Path(__file__).resolve().parent

TOKENS = r"""
  :root{
    --bg:#080b12; --panel:#0e1420; --card:#121a28; --tile:#0c121d;
    --border:rgba(140,160,190,.16); --border-strong:rgba(140,160,190,.30);
    --fg:#e8eef8; --sec:#9aa8bd; --mut:#6b7a91;
    --cyan:#31d0f4; --purple:#a78bfa; --up:#f0524d; --down:#2fbf7a;
    --danger:#f0524d; --success:#2fbf7a; --warning:#e8a33d; --gold:#f4c95d;
    --expired:#5a6a80; --buy:#ff6b5a;
    --mono:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;
    --font:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",system-ui,sans-serif;
    --r-xs:5px; --r-sm:7px; --r-md:10px; --r-lg:13px; --r-xl:15px;
    --sp-1:4px; --sp-2:8px; --sp-3:12px; --sp-4:16px;
  }
  *{box-sizing:border-box}
"""
GRAD = "background-image:radial-gradient(900px 400px at 10% -10%,rgba(49,208,244,.07),transparent),radial-gradient(760px 380px at 95% 0%,rgba(167,139,250,.06),transparent);"

HUB = TOKENS + r"""  body{margin:0;background:var(--bg);color:var(--fg);font-family:var(--font);font-size:14px;line-height:1.5;""" + GRAD + r"""}
  .appbar{position:sticky;top:0;z-index:50;display:flex;align-items:center;gap:14px;padding:9px 18px;background:rgba(8,11,18,.92);backdrop-filter:blur(8px);border-bottom:1px solid var(--border);flex-wrap:wrap}
  .appbar .brand{font-weight:700;font-size:15px;white-space:nowrap;letter-spacing:.3px}
  .appbar .brand span,.appbar .brand b{color:var(--cyan)}
  .appbar .divider{width:1px;height:20px;background:var(--border-strong)}
  .apptab{border:1px solid transparent;background:transparent;color:var(--mut);padding:6px 12px;border-radius:var(--r-sm);cursor:pointer;font-size:13px;font-weight:600;transition:.15s;white-space:nowrap}
  .apptab:hover{color:var(--sec);background:rgba(140,160,190,.08)}
  .apptab.on{color:var(--cyan);background:rgba(49,208,244,.12);border-color:rgba(49,208,244,.3)}
  .appbar .right{margin-left:auto;display:flex;align-items:center;gap:10px;font-size:12px;color:var(--mut)}
  .dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--mut);margin-right:5px;vertical-align:middle}
  .dot.ok{background:var(--success);box-shadow:0 0 8px rgba(47,191,122,.6)}
  .wrap{max-width:1280px;margin:0 auto;padding:18px 20px 48px}
  .view{display:none}.view.on{display:block}
  .hero{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin-bottom:16px;flex-wrap:wrap}
  .hero h1{font-size:20px;margin:0;letter-spacing:.3px}
  .hero p{margin:6px 0 0;color:var(--mut);font-size:13px}
  .badge{display:inline-block;padding:3px 9px;border-radius:20px;font-size:11px;font-family:var(--mono);background:rgba(49,208,244,.1);color:var(--cyan);border:1px solid rgba(49,208,244,.25)}
  .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:14px}
  .mcard{background:linear-gradient(160deg,var(--card),var(--panel));border:1px solid var(--border);border-radius:var(--r-lg);padding:16px;cursor:pointer;transition:.18s}
  .mcard:hover{border-color:rgba(49,208,244,.45);transform:translateY(-2px)}
  .mcard .ic{font-size:22px;margin-bottom:10px}
  .mcard h3{margin:0 0 6px;font-size:15px}
  .mcard .desc{color:var(--mut);font-size:12px;line-height:1.6;min-height:54px}
  .mcard .foot{display:flex;align-items:center;justify-content:space-between;margin-top:12px;padding-top:10px;border-top:1px solid var(--border);font-size:11px;color:var(--mut)}
  .mcard .go{color:var(--cyan);font-weight:600}
  .pill{padding:2px 7px;border-radius:var(--r-xs);font-family:var(--mono);font-size:10px}
  .pill.run{background:rgba(47,191,122,.12);color:var(--success)}
  .pill.api{background:rgba(167,139,250,.12);color:var(--purple)}
  .panel{background:var(--panel);border:1px solid var(--border);border-radius:var(--r-lg);padding:16px;margin-bottom:var(--sp-4)}
  .phead{display:flex;align-items:center;gap:12px;margin-bottom:14px;flex-wrap:wrap}
  .phead .title{font-size:15px;font-weight:700}
  .phead .count{font-size:12px;color:var(--mut)}
  .phead .right{margin-left:auto;display:flex;gap:8px}
  .btn{border:1px solid var(--border-strong);background:rgba(140,160,190,.08);color:var(--sec);padding:7px 13px;border-radius:var(--r-sm);cursor:pointer;font-size:12px;font-weight:600;transition:.15s}
  .btn:hover{color:var(--fg);border-color:var(--cyan)}
  .btn.primary{background:rgba(49,208,244,.14);color:var(--cyan);border-color:rgba(49,208,244,.35)}
  .field{display:flex;flex-direction:column;gap:5px}
  .field label{font-size:11px;color:var(--mut)}
  .field input{background:var(--tile);border:1px solid var(--border);border-radius:var(--r-sm);color:var(--fg);padding:7px 9px;font-family:var(--mono);font-size:13px;width:100%}
  .formrow{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:12px;margin-bottom:16px}
  table{width:100%;border-collapse:collapse;font-size:12px}
  th,td{text-align:right;padding:9px 10px;border-bottom:1px solid var(--border)}
  th:first-child,td:first-child{text-align:left}
  th{color:var(--mut);font-weight:600;font-size:11px}
  .mono{font-family:var(--mono)}
  .up{color:var(--up)}.down{color:var(--down)}
  .grade{font-size:10px;padding:2px 6px;border-radius:var(--r-xs);font-weight:600}
  .grade.strong{background:rgba(240,82,77,.15);color:var(--danger)}
  .grade.watch{background:rgba(232,163,61,.15);color:var(--warning)}
  .statline{display:flex;gap:20px;flex-wrap:wrap;margin:6px 0 18px}
  .stat{min-width:96px}
  .stat .k{color:var(--mut);font-size:11px}
  .stat .v{font-size:22px;font-family:var(--mono);font-weight:700;margin-top:2px}
  iframe{width:100%;height:calc(100vh - 120px);min-height:640px;border:1px solid var(--border);border-radius:var(--r-md);background:var(--bg)}
  .note{color:var(--mut);font-size:12px;line-height:1.7;padding:12px;background:var(--tile);border:1px solid var(--border);border-radius:var(--r-md);margin-top:16px}
  .empty{color:var(--mut);text-align:center;padding:28px;font-size:13px}
  .err{background:rgba(240,82,77,.1);border:1px solid rgba(240,82,77,.3);color:#ff9a96;padding:12px;border-radius:var(--r-sm);font-size:12px;margin-bottom:14px}
  #toast{position:fixed;bottom:26px;left:50%;transform:translateX(-50%) translateY(20px);background:rgba(14,20,32,.96);border:1px solid var(--border-strong);color:var(--fg);padding:10px 18px;border-radius:var(--r-md);font-size:13px;opacity:0;pointer-events:none;transition:.2s;z-index:99}
  #toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
  @media(max-width:720px){.appbar{gap:8px}.appbar .right{margin-left:0;width:100%}}
"""

SCANNER = TOKENS + r"""  body{margin:0;background:var(--bg);color:var(--fg);font-family:var(--font);font-size:14px;line-height:1.5;padding:18px 16px 64px;""" + GRAD + r"""}
  .wrap{max-width:1280px;margin:0 auto}
  .tag{display:inline-block;background:rgba(49,208,244,.12);color:var(--cyan);border:1px solid rgba(49,208,244,.25);border-radius:var(--r-sm);padding:2px 9px;font-size:12px}
  .tag.demo{background:rgba(232,163,61,.12);color:var(--warning);border-color:rgba(232,163,61,.3)}
  .tag.live{background:rgba(47,191,122,.12);color:var(--down);border-color:rgba(47,191,122,.35)}
  h1{font-size:20px;margin:9px 0 4px;font-weight:700;letter-spacing:.3px}
  .lead{color:var(--sec);font-size:13px;margin:0 0 16px}
  .appbar{position:sticky;top:0;z-index:50;display:flex;align-items:center;gap:16px;margin:0 0 14px;padding:9px 14px;border:1px solid var(--border-strong);border-radius:var(--r-lg);background:rgba(10,15,24,.92);backdrop-filter:blur(10px);flex-wrap:wrap}
  .appbar .brand{font-weight:700;font-size:14px;color:var(--fg);white-space:nowrap;letter-spacing:.3px}
  .appbar .brand span{color:var(--cyan)}
  .appbar .divider{width:1px;height:20px;background:var(--border-strong)}
  .appnav{display:flex;gap:4px;flex:1;flex-wrap:wrap}
  .apptab{border:1px solid transparent;background:transparent;color:var(--mut);border-radius:var(--r-sm);padding:6px 13px;font-size:13px;font-weight:600;cursor:pointer;transition:.15s;white-space:nowrap}
  .apptab:hover{color:var(--sec);background:rgba(140,160,190,.08)}
  .apptab.on{color:var(--cyan);background:rgba(49,208,244,.12);border-color:rgba(49,208,244,.3)}
  .appbar .right{display:flex;align-items:center;gap:8px;color:var(--mut);font-size:12px;white-space:nowrap}
  .appbar .pill{font-family:var(--mono);font-size:11px;color:var(--down);background:rgba(47,191,122,.1);border:1px solid rgba(47,191,122,.3);border-radius:20px;padding:2px 9px}
  .toolbar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;border:1px solid var(--border-strong);border-radius:var(--r-lg);padding:10px 14px;background:rgba(14,20,32,.72);margin-bottom:13px}
  .toolbar .sep{width:1px;height:20px;background:var(--border-strong)}
  .toolbar .hint{color:var(--mut);font-size:12px;margin-right:auto}
  .btn{border:1px solid rgba(49,208,244,.32);color:var(--cyan);background:rgba(49,208,244,.05);border-radius:var(--r-sm);padding:7px 13px;font-size:13px;font-weight:600;cursor:pointer;transition:.15s}
  .btn:hover{background:rgba(49,208,244,.15);border-color:var(--cyan)}
  .btn.primary{background:rgba(49,208,244,.16);border-color:var(--cyan)}
  .btn.buy{background:rgba(255,107,90,.15);border-color:rgba(255,107,90,.5);color:var(--buy)}
  .btn.ghost{border-color:var(--border-strong);color:var(--mut);background:transparent}
  .btn:disabled{opacity:.45;cursor:not-allowed}
  .sel{background:var(--tile);border:1px solid var(--border-strong);border-radius:var(--r-sm);color:var(--fg);padding:6px 9px;font-size:13px;outline:none}
  .sel:focus{border-color:var(--cyan)}
  .flow{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:7px;margin-bottom:14px}
  .step{border:1px solid var(--border);border-radius:var(--r-md);background:rgba(12,18,29,.6);padding:8px 10px}
  .step .n{font-family:var(--mono);font-size:11px;color:var(--cyan);font-weight:700}
  .step .t{font-size:12px;font-weight:600;margin:2px 0 1px}
  .step .d{font-size:11px;color:var(--mut);line-height:1.4}
  .stats{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px;margin-bottom:14px}
  .stat{border:1px solid var(--border);border-radius:var(--r-md);background:rgba(18,26,40,.5);padding:10px 13px}
  .stat .k{font-size:12px;color:var(--mut)}
  .stat .v{font-family:var(--mono);font-size:24px;font-weight:700;margin-top:2px;line-height:1.1}
  .stat .v small{font-size:12px;font-weight:500;color:var(--mut);margin-left:3px}
  .stat.cy .v{color:var(--cyan)}.stat.pu .v{color:var(--purple)}
  .stat.buy .v{color:var(--buy)}.stat.gd .v{color:var(--gold)}.stat.dn .v{color:var(--down)}
  .tabs{display:flex;gap:6px;margin-bottom:12px;border-bottom:1px solid var(--border);flex-wrap:wrap}
  .tab{border:none;background:transparent;color:var(--mut);font-size:14px;font-weight:600;padding:9px 17px;cursor:pointer;border-bottom:2px solid transparent;transition:.15s}
  .tab:hover{color:var(--sec)}
  .tab.on{color:var(--cyan);border-bottom-color:var(--cyan)}
  .view{display:none}.view.on{display:block}
  .panel{border:1px solid var(--border-strong);border-radius:var(--r-lg);background:rgba(14,20,32,.72);overflow:hidden;margin-bottom:15px}
  .phead{display:flex;align-items:center;gap:10px;padding:11px 14px;flex-wrap:wrap;border-bottom:1px solid var(--border)}
  .phead .title{font-size:15px;font-weight:700}
  .phead .count{font-family:var(--mono);font-size:12px;color:var(--mut);background:rgba(140,160,190,.09);border-radius:var(--r-xs);padding:2px 8px}
  .phead .right{margin-left:auto;display:flex;align-items:center;gap:8px;color:var(--mut);font-size:12px}
  .legend{padding:7px 14px;border-bottom:1px solid var(--border);color:var(--mut);font-size:12px;display:flex;gap:15px;flex-wrap:wrap;align-items:center}
  .legend b{color:var(--sec);font-weight:600}
  .dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:5px;vertical-align:middle}
  .scanbar{padding:10px 14px;border-bottom:1px solid var(--border);background:rgba(8,11,18,.3)}
  .scanbar .row{display:flex;align-items:center;gap:10px;font-size:12px;color:var(--sec)}
  .scanbar .row .st{margin-left:auto;font-family:var(--mono);color:var(--cyan)}
  .track{height:6px;border-radius:4px;background:rgba(140,160,190,.1);overflow:hidden;margin-top:7px}
  .track i{display:block;height:100%;width:0;border-radius:4px;background:linear-gradient(90deg,var(--cyan),var(--purple));transition:width .18s linear}
  .cards{padding:11px;display:flex;flex-direction:column;gap:10px}
  .scard{position:relative;border:1px solid var(--border-strong);border-radius:var(--r-lg);background:rgba(18,26,40,.55);padding:11px 14px 11px 18px;transition:.15s;cursor:pointer}
  .scard:hover{border-color:rgba(49,208,244,.45);background:rgba(18,26,40,.8)}
  .scard.s-strong{border-color:rgba(255,107,90,.5);background:rgba(255,107,90,.045)}
  .scard.s-watch{border-color:rgba(232,163,61,.4)}
  .scard .bar{position:absolute;left:0;top:11px;bottom:11px;width:3px;border-radius:0 4px 4px 0}
  .scard.s-strong .bar{background:var(--buy)}.scard.s-watch .bar{background:var(--warning)}
  .scard.s-observe .bar{background:var(--mut)}.scard.s-none .bar{background:var(--expired)}
  .l1{display:flex;align-items:center;gap:8px;min-width:0;flex-wrap:wrap}
  .rank{font-family:var(--mono);font-size:12px;font-weight:700;color:var(--bg);background:var(--gold);border-radius:var(--r-xs);padding:1px 7px;flex:none}
  .name{font-size:16px;font-weight:700;white-space:nowrap}
  .code{font-family:var(--mono);font-size:12px;color:var(--mut);background:rgba(140,160,190,.09);border-radius:4px;padding:1px 6px;flex:none}
  .badge{font-size:11px;font-weight:700;border-radius:var(--r-xs);padding:2px 7px;flex:none}
  .badge.strong{color:var(--buy);background:rgba(255,107,90,.14);border:1px solid rgba(255,107,90,.4)}
  .badge.watch{color:var(--warning);background:rgba(232,163,61,.12);border:1px solid rgba(232,163,61,.35)}
  .badge.observe{color:var(--sec);background:rgba(140,160,190,.1);border:1px solid var(--border-strong)}
  .badge.none{color:var(--mut);background:rgba(90,106,128,.1);border:1px solid rgba(90,106,128,.3)}
  .chg{margin-left:auto;font-family:var(--mono);font-size:18px;font-weight:700;flex:none}
  .up{color:var(--up)}.down{color:var(--down)}
  .l2{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:7px;margin-top:10px}
  .tile{border:1px solid var(--border);background:rgba(8,11,18,.42);border-radius:var(--r-md);padding:6px 9px;min-width:0}
  .tile .k{font-size:11px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .tile .v{font-family:var(--mono);font-size:17px;font-weight:700;line-height:1.25;margin-top:1px}
  .tile .s{font-family:var(--mono);font-size:10px;color:var(--mut);margin-top:1px}
  .tile.hi .v{color:var(--up)}.tile.lo .v{color:var(--down)}.tile.cy .v{color:var(--cyan)}
  .tile.pu .v{color:var(--purple)}.tile.gd .v{color:var(--gold)}
  .l3{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:10px;padding-top:9px;border-top:1px solid var(--border)}
  .posrow{display:flex;align-items:center;gap:7px;flex:1;min-width:220px;font-size:11px;color:var(--mut)}
  .posbar{position:relative;flex:1;height:5px;border-radius:3px;background:linear-gradient(90deg,rgba(47,191,122,.55),rgba(232,163,61,.4),rgba(240,82,77,.5))}
  .posbar i{position:absolute;top:-3px;width:3px;height:11px;background:var(--fg);border-radius:2px;box-shadow:0 0 6px rgba(255,255,255,.5)}
  .metrics{display:flex;gap:12px;flex-wrap:wrap;font-size:12px;color:var(--mut)}
  .metrics b{font-family:var(--mono);color:var(--sec);font-weight:600}
  .score{margin-left:auto;font-family:var(--mono);font-size:13px;font-weight:700;color:var(--gold)}
  .detail{display:none;margin-top:10px;padding:11px;border-top:1px dashed var(--border-strong);background:rgba(8,11,18,.4);border-radius:var(--r-sm);font-size:12px}
  .scard.open .detail{display:block}
  .detail .grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
  .detail h4{margin:0 0 6px;font-size:12px;color:var(--cyan);font-weight:700}
  .frow{display:flex;align-items:center;gap:8px;margin-bottom:5px;color:var(--sec)}
  .frow .fn{width:96px;flex:none;color:var(--mut)}
  .frow .fb{flex:1;height:5px;border-radius:3px;background:rgba(140,160,190,.12);overflow:hidden}
  .frow .fb i{display:block;height:100%;background:var(--cyan);border-radius:3px}
  .frow .fv{width:34px;text-align:right;font-family:var(--mono);color:var(--fg)}
  .empty{padding:36px 15px;text-align:center;color:var(--mut);font-size:13px}
  .btstats{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:9px;margin-bottom:14px}
  .btstat{border:1px solid var(--border);border-radius:var(--r-md);background:rgba(18,26,40,.5);padding:10px 12px}
  .btstat .k{font-size:11px;color:var(--mut)}
  .btstat .v{font-family:var(--mono);font-size:22px;font-weight:700;margin-top:2px}
  .curve-wrap{padding:14px}
  svg.curve{width:100%;height:250px;display:block}
  table{width:100%;border-collapse:collapse;font-size:12px}
  th,td{text-align:left;padding:8px 12px;border-bottom:1px solid var(--border);white-space:nowrap}
  th{color:var(--mut);font-weight:600;font-size:11px;background:rgba(8,11,18,.3);position:sticky;top:0}
  .tblwrap{max-height:340px;overflow:auto}
  .pill{font-size:11px;border-radius:var(--r-xs);padding:1px 7px;font-weight:600}
  .heatwrap{padding:14px;overflow:auto}
  table.heat td{text-align:center;padding:9px 6px;border:2px solid var(--bg);border-radius:var(--r-sm);font-family:var(--mono);font-weight:700;font-size:13px;min-width:66px}
  .heat .axis{background:rgba(8,11,18,.5);color:var(--sec);font-family:inherit;font-weight:600;font-size:11px}
  .optnote{padding:10px 14px;border-top:1px solid var(--border);font-size:12px;color:var(--sec);line-height:1.6}
  .optnote b{color:var(--down);font-family:var(--mono)}
  .note{max-width:1280px;margin:16px auto 0;color:var(--sec);font-size:12px;line-height:1.75;border-left:3px solid var(--purple);padding-left:14px}
  .note b{color:var(--fg)}
  #toast{position:fixed;left:50%;bottom:26px;transform:translateX(-50%) translateY(20px);background:#162033;border:1px solid var(--border-strong);border-radius:var(--r-md);padding:10px 18px;color:var(--fg);font-size:13px;box-shadow:0 12px 40px rgba(0,0,0,.5);opacity:0;pointer-events:none;transition:.25s;z-index:999;max-width:90vw}
  #toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
  @media(max-width:1000px){.flow{grid-template-columns:repeat(3,1fr)}.stats{grid-template-columns:repeat(3,1fr)}.btstats{grid-template-columns:repeat(3,1fr)}.l2{grid-template-columns:repeat(3,1fr)}}
  @media(max-width:620px){.flow,.stats,.btstats,.l2{grid-template-columns:repeat(2,1fr)}.appbar{gap:8px}.apptab{padding:5px 9px;font-size:12px}.wrap{padding-left:8px;padding-right:8px}}
"""

STRENGTH = TOKENS + r"""  body{margin:0;background:var(--bg);color:var(--fg);font-family:var(--font);font-size:14px;line-height:1.5;padding:18px 16px 64px;""" + GRAD + r"""}
  .wrap{max-width:1160px;margin:0 auto}
  .tag{display:inline-block;background:rgba(49,208,244,.12);color:var(--cyan);border:1px solid rgba(49,208,244,.25);border-radius:var(--r-sm);padding:2px 9px;font-size:12px}
  .tag.demo{background:rgba(232,163,61,.12);color:var(--warning);border-color:rgba(232,163,61,.3)}
  h1{font-size:20px;margin:10px 0 4px;font-weight:700;letter-spacing:.3px}
  .lead{color:var(--sec);font-size:13px;margin:0 0 16px}
  .toolbar{display:flex;align-items:center;gap:12px;flex-wrap:wrap;border:1px solid var(--border-strong);border-radius:var(--r-lg);padding:11px 14px;background:rgba(14,20,32,.72);margin-bottom:14px}
  .toolbar .trade-date{font-family:var(--mono);font-size:15px;font-weight:700;color:var(--cyan)}
  .toolbar .sep{width:1px;height:20px;background:var(--border-strong)}
  .toolbar .hint{color:var(--mut);font-size:12px;margin-right:auto}
  .btn{border:1px solid rgba(49,208,244,.32);color:var(--cyan);background:rgba(49,208,244,.05);border-radius:var(--r-sm);padding:7px 14px;font-size:13px;font-weight:600;cursor:pointer;transition:.15s}
  .btn:hover{background:rgba(49,208,244,.15);border-color:var(--cyan)}
  .btn.primary{background:rgba(49,208,244,.16);border-color:var(--cyan);box-shadow:0 0 16px rgba(49,208,244,.12)}
  .btn.warn{border-color:rgba(232,163,61,.4);color:var(--warning);background:rgba(232,163,61,.06)}
  .btn.warn:hover{background:rgba(232,163,61,.15)}
  .btn:disabled{opacity:.45;cursor:not-allowed}
  .flow{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:14px}
  .step{border:1px solid var(--border);border-radius:var(--r-md);background:rgba(12,18,29,.6);padding:10px 12px;position:relative}
  .step .n{font-family:var(--mono);font-size:12px;color:var(--cyan);font-weight:700}
  .step .t{font-size:13px;font-weight:600;margin:3px 0 2px}
  .step .d{font-size:12px;color:var(--mut);line-height:1.45}
  .step:not(:last-child):after{content:"›";position:absolute;right:-8px;top:50%;transform:translateY(-50%);color:rgba(140,160,190,.55);font-size:24px;z-index:2;line-height:1}
  .stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:16px}
  .stat{border:1px solid var(--border);border-radius:var(--r-md);background:rgba(18,26,40,.5);padding:11px 14px}
  .stat .k{font-size:12px;color:var(--mut)}
  .stat .v{font-family:var(--mono);font-size:24px;font-weight:700;margin-top:2px;line-height:1.1}
  .stat .v small{font-size:13px;font-weight:500;color:var(--mut);margin-left:3px}
  .stat.pending .v{color:var(--warning)}.stat.confirmed .v{color:var(--down)}
  .stat.formal .v{color:var(--cyan)}.stat.expired .v{color:var(--expired)}
  .panel{border:1px solid var(--border-strong);border-radius:var(--r-lg);background:rgba(14,20,32,.72);overflow:hidden;margin-bottom:16px}
  .phead{display:flex;align-items:center;gap:10px;padding:12px 15px;flex-wrap:wrap;border-bottom:1px solid var(--border)}
  .phead .title{font-size:15px;font-weight:700}
  .phead .count{font-family:var(--mono);font-size:12px;color:var(--mut);background:rgba(140,160,190,.09);border-radius:var(--r-xs);padding:2px 8px}
  .phead .right{margin-left:auto;display:flex;align-items:center;gap:8px;color:var(--mut);font-size:12px}
  .legend{padding:8px 15px;border-bottom:1px solid var(--border);color:var(--mut);font-size:12px;display:flex;gap:16px;flex-wrap:wrap;align-items:center}
  .legend b{color:var(--sec);font-weight:600}
  .dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:5px;vertical-align:middle}
  .cards{padding:11px;display:flex;flex-direction:column;gap:10px}
  .hcard{position:relative;border:1px solid var(--border-strong);border-radius:var(--r-lg);background:rgba(18,26,40,.55);padding:12px 15px 12px 19px;transition:border-color .15s,background .15s,opacity .2s}
  .hcard:hover{border-color:rgba(49,208,244,.4)}
  .hcard.confirmed{border-color:rgba(47,191,122,.4);background:rgba(47,191,122,.05)}
  .hcard.expired{opacity:.55}
  .hcard .bar{position:absolute;left:0;top:12px;bottom:12px;width:3px;border-radius:0 4px 4px 0}
  .hcard.pending .bar{background:var(--warning)}
  .hcard.confirmed .bar{background:var(--down)}
  .hcard.expired .bar{background:var(--expired)}
  .l1{display:flex;align-items:center;gap:9px;min-width:0;flex-wrap:wrap}
  .rank{font-family:var(--mono);font-size:12px;font-weight:700;color:var(--bg);background:var(--gold);border-radius:var(--r-xs);padding:1px 7px;flex:none}
  .name{font-size:16px;font-weight:700;white-space:nowrap}
  .code{font-family:var(--mono);font-size:12px;color:var(--mut);background:rgba(140,160,190,.09);border-radius:4px;padding:1px 6px;flex:none}
  .periods{font-family:var(--mono);font-size:11px;color:var(--sec);border:1px solid var(--border);border-radius:4px;padding:1px 6px;flex:none}
  .status{margin-left:auto;flex:none;font-size:12px;font-weight:700;border-radius:var(--r-sm);padding:3px 10px}
  .status.pending{color:var(--warning);background:rgba(232,163,61,.12);border:1px solid rgba(232,163,61,.35)}
  .status.confirmed{color:var(--down);background:rgba(47,191,122,.12);border:1px solid rgba(47,191,122,.35)}
  .status.expired{color:var(--expired);background:rgba(90,106,128,.12);border:1px solid rgba(90,106,128,.3)}
  .l2{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-top:11px}
  .tile{border:1px solid var(--border);background:rgba(8,11,18,.42);border-radius:var(--r-md);padding:7px 10px;min-width:0}
  .tile .k{font-size:11px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .tile .v{font-family:var(--mono);font-size:17px;font-weight:700;line-height:1.25;margin-top:1px}
  .tile .v.up{color:var(--up)}.tile .v.cy{color:var(--cyan)}.tile .v.pu{color:var(--purple)}
  .tile .s{font-family:var(--mono);font-size:11px;color:var(--mut);margin-top:1px}
  .l3{display:flex;align-items:flex-end;gap:10px;flex-wrap:wrap;margin-top:11px;padding-top:11px;border-top:1px solid var(--border)}
  .field{display:flex;flex-direction:column;gap:4px;min-width:130px;flex:1}
  .field label{font-size:12px;color:var(--sec)}
  .field input{width:100%;background:var(--tile);border:1px solid var(--border-strong);border-radius:var(--r-sm);color:var(--fg);padding:7px 9px;font-family:var(--mono);font-size:14px;outline:none;transition:.15s}
  .field input:focus{border-color:var(--cyan);box-shadow:0 0 0 2px rgba(49,208,244,.12)}
  .field input::placeholder{color:var(--mut);opacity:.6}
  .mini-btn{border:1px solid rgba(49,208,244,.32);color:var(--cyan);background:rgba(49,208,244,.05);border-radius:var(--r-sm);padding:8px 15px;font-size:13px;font-weight:600;cursor:pointer;white-space:nowrap;transition:.15s;height:36px}
  .mini-btn:hover{background:rgba(49,208,244,.16)}
  .mini-btn.ghost{border-color:var(--border-strong);color:var(--mut);background:transparent}
  .mini-btn.ghost:hover{color:var(--sec);background:rgba(140,160,190,.08)}
  .mini-btn.red{border-color:rgba(240,82,77,.35);color:var(--up);background:rgba(240,82,77,.06)}
  .mini-btn.red:hover{background:rgba(240,82,77,.15)}
  .confirmed-line{display:flex;gap:18px;flex-wrap:wrap;margin-top:11px;padding-top:11px;border-top:1px solid var(--border);font-size:13px;align-items:center}
  .confirmed-line .it{color:var(--mut)}.confirmed-line .it b{font-family:var(--mono);color:var(--down);font-size:15px;margin-left:5px}
  .expire-note{margin-top:10px;font-size:12px;color:var(--expired);display:flex;align-items:center;gap:6px}
  table{width:100%;border-collapse:collapse;font-size:13px}
  th,td{text-align:left;padding:10px 15px;border-bottom:1px solid var(--border)}
  th{color:var(--mut);font-weight:600;font-size:12px;background:rgba(8,11,18,.3)}
  td .code{font-size:11px}
  .mono{font-family:var(--mono)}.up-txt{color:var(--up)}.down-txt{color:var(--down)}
  .rowbtn{border:1px solid var(--border-strong);color:var(--mut);background:transparent;border-radius:var(--r-sm);padding:3px 9px;font-size:12px;cursor:pointer}
  .rowbtn:hover{color:var(--up);border-color:rgba(240,82,77,.4)}
  .empty{padding:24px 15px;text-align:center;color:var(--mut);font-size:13px}
  details.expired-panel summary{cursor:pointer;list-style:none}
  details.expired-panel summary::-webkit-details-marker{display:none}
  .caret{display:inline-block}
  details.expired-panel .phead .caret{transition:transform .15s;color:var(--mut)}
  details[open].expired-panel .phead .caret{transform:rotate(90deg)}
  .note{max-width:1160px;margin:18px auto 0;color:var(--sec);font-size:12px;line-height:1.75;border-left:3px solid var(--purple);padding-left:14px}
  .note b{color:var(--fg)}
  #toast{position:fixed;left:50%;bottom:26px;transform:translateX(-50%) translateY(20px);background:#162033;border:1px solid var(--border-strong);border-radius:var(--r-md);padding:10px 18px;color:var(--fg);font-size:13px;box-shadow:0 12px 40px rgba(0,0,0,.5);opacity:0;pointer-events:none;transition:.25s;z-index:999;max-width:90vw}
  #toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
  @media(max-width:860px){.flow,.stats{grid-template-columns:repeat(2,minmax(0,1fr))}.l2{grid-template-columns:repeat(2,minmax(0,1fr))}.toolbar .hint{display:none}}
"""

HOLDINGS = TOKENS + r"""  body{margin:0;background:var(--bg);color:var(--fg);font-family:var(--font);font-size:14px;line-height:1.5;padding:18px 16px 64px;""" + GRAD + r"""}
  .wrap{max-width:1020px;margin:0 auto}
  .tag{display:inline-block;background:rgba(49,208,244,.12);color:var(--cyan);border:1px solid rgba(49,208,244,.25);border-radius:var(--r-sm);padding:2px 9px;font-size:12px}
  .tag.demo{background:rgba(232,163,61,.12);color:var(--warning);border-color:rgba(232,163,61,.3)}
  h1{font-size:20px;margin:10px 0 4px;font-weight:700;letter-spacing:.3px}
  .lead{color:var(--sec);font-size:13px;margin:0 0 16px}
  .panel{border:1px solid var(--border-strong);border-radius:var(--r-lg);background:rgba(14,20,32,.72);overflow:hidden;margin-bottom:14px}
  .phead{display:flex;align-items:center;gap:9px;padding:11px 15px;flex-wrap:wrap;border-bottom:1px solid var(--border)}
  .phead .title{font-size:15px;font-weight:700;cursor:pointer;user-select:none}
  .phead .count{font-family:var(--mono);font-size:12px;color:var(--mut);background:rgba(140,160,190,.09);border-radius:var(--r-xs);padding:2px 8px}
  .phead .right{margin-left:auto;display:flex;align-items:center;gap:8px;color:var(--mut);font-size:12px}
  .iconbtn{border:1px solid var(--border-strong);background:rgba(140,160,190,.06);color:var(--sec);width:26px;height:26px;border-radius:var(--r-sm);cursor:pointer;font-size:13px;line-height:1;transition:.15s}
  .iconbtn:hover{color:var(--cyan);border-color:rgba(49,208,244,.4)}
  .eval-toolbar{display:flex;align-items:center;gap:12px;flex-wrap:wrap;padding:11px 15px;border-bottom:1px solid var(--border);background:rgba(12,18,29,.55)}
  .eval-toolbar .stamp{font-size:13px;color:var(--sec)}
  .eval-toolbar .stamp b{color:var(--cyan);font-family:var(--mono);font-weight:700}
  .eval-btn{margin-left:auto;border:1px solid rgba(49,208,244,.4);color:#04121a;background:var(--cyan);border-radius:var(--r-sm);padding:6px 15px;font-size:13px;font-weight:700;cursor:pointer;transition:.15s}
  .eval-btn:hover{box-shadow:0 0 16px rgba(49,208,244,.3)}
  .eval-grid{display:grid;grid-template-columns:repeat(5,1fr);gap:8px;padding:12px 15px}
  .eval-item{position:relative;border:1px solid var(--border);background:rgba(12,18,29,.6);border-radius:var(--r-md);padding:12px 6px 10px;display:flex;flex-direction:column;align-items:center;gap:6px;cursor:pointer;transition:.15s;min-height:76px}
  .eval-item:hover{border-color:rgba(49,208,244,.4);background:rgba(49,208,244,.05)}
  .eval-item .ico{font-size:22px;line-height:1;filter:grayscale(.2)}
  .eval-item .lbl{font-size:12px;color:var(--sec);white-space:nowrap}
  .eval-item .badge{position:absolute;top:4px;right:5px;background:var(--up);color:#fff;font-family:var(--mono);font-size:10px;font-weight:700;border-radius:9px;padding:1px 6px;min-width:20px;text-align:center;box-shadow:0 2px 8px rgba(0,0,0,.4)}
  .eval-item.holdings-entry{border-color:rgba(244,201,93,.45);background:rgba(244,201,93,.06)}
  .eval-item.holdings-entry .ico{filter:none}
  .eval-item.holdings-entry .lbl{color:var(--gold);font-weight:700}
  .eval-item.holdings-entry.linked{border-color:var(--gold);background:rgba(244,201,93,.14);box-shadow:0 0 0 1px rgba(244,201,93,.25),0 0 18px rgba(244,201,93,.1)}
  .eval-item.holdings-entry.linked:after{content:"✓ 已打通";position:absolute;bottom:3px;right:4px;background:var(--gold);color:#1a1405;font-size:8px;font-weight:700;border-radius:8px;padding:1px 5px;white-space:nowrap}
  .value-tabs{display:flex;gap:6px;padding:0 15px 13px;flex-wrap:wrap}
  .vt{border:1px solid var(--border);background:transparent;color:var(--mut);border-radius:16px;padding:4px 13px;font-size:12px;cursor:pointer;transition:.15s}
  .vt:hover{color:var(--sec)}
  .vt.on{color:var(--cyan);border-color:rgba(49,208,244,.45);background:rgba(49,208,244,.1);font-weight:600}
  .bridge-note{margin:0 15px 13px;border:1px dashed rgba(244,201,93,.4);border-radius:var(--r-sm);background:rgba(244,201,93,.05);padding:8px 12px;font-size:12px;color:var(--sec);line-height:1.6}
  .bridge-note b{color:var(--gold)}
  .bridge-note .ok{color:var(--down)}
  .legend{padding:7px 15px;border-bottom:1px solid var(--border);color:var(--mut);font-size:12px;display:flex;gap:15px;flex-wrap:wrap;align-items:center}
  .legend b{color:var(--sec);font-weight:600}
  .dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:5px;vertical-align:middle}
  .summary{padding:10px 15px;display:flex;align-items:center;gap:14px;flex-wrap:wrap;font-size:12px;border-bottom:1px solid var(--border)}
  .summary .grp{display:flex;gap:12px;flex-wrap:wrap;align-items:center}
  .summary .k{color:var(--mut)}
  .summary .v{font-family:var(--mono);font-weight:700;color:var(--fg)}
  .summary .v.up{color:var(--up)}.summary .v.down{color:var(--down)}
  .summary .sep{width:1px;height:16px;background:var(--border-strong)}
  .summary .acts{margin-left:auto;display:flex;gap:8px}
  .btn{border:1px solid rgba(49,208,244,.32);color:var(--cyan);background:rgba(49,208,244,.05);border-radius:var(--r-sm);padding:6px 12px;font-size:12px;font-weight:600;cursor:pointer;transition:.15s}
  .btn:hover{background:rgba(49,208,244,.15)}
  .btn.ghost{border-color:var(--border-strong);color:var(--sec);background:transparent}
  .btn.ghost:hover{color:var(--cyan)}
  .cards{padding:11px;display:flex;flex-direction:column;gap:10px}
  .hcard{position:relative;border:1px solid var(--border-strong);border-radius:var(--r-lg);background:rgba(18,26,40,.55);padding:12px 15px 12px 19px;transition:border-color .15s}
  .hcard:hover{border-color:rgba(49,208,244,.4)}
  .hcard.held{border-color:rgba(244,201,93,.4);background:rgba(244,201,93,.04)}
  .hcard .bar{position:absolute;left:0;top:12px;bottom:12px;width:3px;border-radius:0 4px 4px 0;background:var(--cyan)}
  .l1{display:flex;align-items:center;gap:9px;min-width:0;flex-wrap:wrap}
  .rank{font-family:var(--mono);font-size:12px;font-weight:700;color:var(--bg);background:var(--gold);border-radius:var(--r-xs);padding:1px 7px;flex:none}
  .name{font-size:16px;font-weight:700;white-space:nowrap;cursor:pointer;border-bottom:1px dashed transparent}
  .name:hover{color:var(--cyan);border-bottom-color:var(--cyan)}
  .code{font-family:var(--mono);font-size:12px;color:var(--mut);background:rgba(140,160,190,.09);border-radius:4px;padding:1px 6px;flex:none}
  .stoplbl{font-family:var(--mono);font-size:11px;color:var(--mut);border:1px solid var(--border);border-radius:4px;padding:1px 6px;flex:none}
  .ops{margin-left:auto;display:flex;gap:6px;flex-wrap:wrap}
  .op{border:1px solid var(--border-strong);color:var(--sec);background:rgba(140,160,190,.05);border-radius:var(--r-sm);padding:4px 9px;font-size:12px;font-weight:600;cursor:pointer;transition:.15s}
  .op:hover{color:var(--cyan);border-color:rgba(49,208,244,.45)}
  .op.sell{border-color:rgba(240,82,77,.4);color:var(--up)}
  .op.t{border-color:rgba(167,139,250,.4);color:var(--purple)}
  .op.add{border-color:rgba(49,208,244,.4);color:var(--cyan)}
  .op.hold.on{color:var(--gold);border-color:rgba(244,201,93,.5);background:rgba(244,201,93,.1)}
  .l2{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-top:11px}
  .tile{border:1px solid var(--border);background:rgba(8,11,18,.42);border-radius:var(--r-md);padding:7px 10px;min-width:0}
  .tile .k{font-size:11px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .tile .v{font-family:var(--mono);font-size:17px;font-weight:700;line-height:1.25;margin-top:1px}
  .tile .v.up{color:var(--up)}.tile .v.down{color:var(--down)}.tile .v.cy{color:var(--cyan)}
  .tile .s{font-family:var(--mono);font-size:11px;color:var(--mut);margin-top:1px}
  .l3{display:grid;grid-template-columns:1.15fr 1fr;gap:13px;margin-top:11px;padding-top:11px;border-top:1px solid var(--border)}
  .fc-title{font-size:12px;color:var(--sec);font-weight:700;margin-bottom:7px}
  .predline{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;margin-bottom:8px}
  .predline .it{color:var(--mut)}.predline .it b{font-family:var(--mono);font-size:14px;margin-left:4px}
  .ohlc{display:flex;gap:11px;flex-wrap:wrap;font-family:var(--mono);font-size:12px;color:var(--sec)}
  .ohlc b{color:var(--fg)}.ohlc .c{color:var(--up);font-weight:700}
  .range{margin-top:9px;position:relative;height:26px}
  .range .track{position:absolute;left:0;right:0;top:12px;height:4px;border-radius:3px;background:linear-gradient(90deg,var(--down),var(--gold),var(--up))}
  .range .pt{position:absolute;top:7px;width:9px;height:9px;border-radius:50%;transform:translateX(-50%);border:2px solid var(--bg)}
  .range .pt.cost{background:var(--purple)}
  .range .pt.now{background:var(--cyan);box-shadow:0 0 0 2px rgba(49,208,244,.3)}
  .range .lab{position:absolute;top:17px;font-size:10px;color:var(--mut);transform:translateX(-50%);font-family:var(--mono)}
  .range .lowlab{left:0;transform:none}.range .highlab{right:0;transform:none}
  .meta{display:flex;gap:12px;flex-wrap:wrap;font-size:11px;color:var(--mut);margin-top:6px}
  .meta .auto{color:var(--down)}.meta .conf-low{color:var(--warning)}
  .judge-t{font-size:12px;line-height:1.7}
  .judge-t .row{display:flex;gap:7px;margin-bottom:5px}
  .judge-t .row .k{color:var(--mut);flex:none;width:38px}
  .judge-t .row .v{color:var(--sec)}
  .judge-t .warn{color:var(--warning)}
  .judge-t .plan{color:var(--cyan)}
  .judge-t .sl{color:var(--up)}.judge-t .tp{color:var(--down)}
  .empty{padding:24px;text-align:center;color:var(--mut);font-size:13px}
  .note{max-width:1020px;margin:16px auto 0;color:var(--sec);font-size:12px;line-height:1.75;border-left:3px solid var(--purple);padding-left:14px}
  .note b{color:var(--fg)}
  .mask{position:fixed;inset:0;background:rgba(3,6,12,.72);display:none;align-items:center;justify-content:center;z-index:900;padding:16px}
  .mask.on{display:flex}
  .dlg{width:100%;max-width:420px;background:var(--panel);border:1px solid var(--border-strong);border-radius:var(--r-xl);padding:20px;box-shadow:0 20px 70px rgba(0,0,0,.6)}
  .dlg h3{margin:0 0 4px;font-size:17px}
  .dlg .sub{color:var(--mut);font-size:12px;margin-bottom:16px}
  .dlg .field{margin-bottom:12px}
  .dlg .field label{display:block;font-size:12px;color:var(--sec);margin-bottom:5px}
  .dlg .field input{width:100%;background:var(--tile);border:1px solid var(--border-strong);border-radius:var(--r-sm);color:var(--fg);padding:9px 11px;font-family:var(--mono);font-size:14px;outline:none}
  .dlg .field input:focus{border-color:var(--cyan);box-shadow:0 0 0 2px rgba(49,208,244,.12)}
  .dlg .hint{font-size:11px;color:var(--mut);margin-top:4px}
  .dlg .acts{display:flex;gap:9px;justify-content:flex-end;margin-top:18px}
  .dlg .primary{background:var(--cyan);border-color:var(--cyan);color:#04121a}
  .dlg .primary.sell{background:var(--up);border-color:var(--up);color:#fff}
  #toast{position:fixed;left:50%;bottom:26px;transform:translateX(-50%) translateY(20px);background:#162033;border:1px solid var(--border-strong);border-radius:var(--r-md);padding:10px 18px;color:var(--fg);font-size:13px;box-shadow:0 12px 40px rgba(0,0,0,.5);opacity:0;pointer-events:none;transition:.25s;z-index:999;max-width:90vw}
  #toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
  @media(max-width:760px){.eval-grid{grid-template-columns:repeat(3,1fr)}.l2{grid-template-columns:repeat(2,1fr)}.l3{grid-template-columns:1fr}}
"""

CSS = {
    "hub.html": HUB,
    "fullmarket-scanner.html": SCANNER,
    "strength-top5-temp-holdings.html": STRENGTH,
    "holdings-entry-bridge.html": HOLDINGS,
}

for name, css in CSS.items():
    p = P / name
    s = p.read_text(encoding="utf-8")
    s2, n = re.subn(r"<style\b[^>]*>.*?</style>", "<style>\n" + css + "</style>", s, count=1, flags=re.S)
    assert n == 1, f"{name}: 未找到唯一 style 块 (n={n})"
    # 用二进制写入并归一化为 LF，避免 Windows 文本模式引入 CRLF 破坏测试脚本的精确注入
    p.write_bytes(s2.replace("\r\n", "\n").encode("utf-8"))
    print("POLISHED:", name, "style bytes:", len(css.encode("utf-8")))
print("DONE")
