"use strict";
const id = key => document.getElementById(key);
const nodes = selector => [...document.querySelectorAll(selector)];
const number = v => typeof v === "number" && Number.isFinite(v);
const fmt = (v, suffix = "") => number(v) ? v + suffix : "—";
const pct = v => fmt(v, "%");
const pad = n => String(n).padStart(2, "0");
function clock(stamp, day = false) {
  if (!stamp) return "—";
  const d = new Date(stamp * 1000);
  const t = pad(d.getHours()) + ":" + pad(d.getMinutes());
  return day ? pad(d.getMonth()+1) + "/" + pad(d.getDate()) + " " + t : t + ":" + pad(d.getSeconds());
}
function elapsed(value) {
  if (!number(value)) return "—";
  const n = Math.max(0,Math.floor(value));
  if (n >= 86400) return Math.floor(n/86400)+"天 "+Math.floor(n%86400/3600)+"小时";
  if (n >= 3600) return Math.floor(n/3600)+"小时 "+Math.floor(n%3600/60)+"分";
  return n>=60 ? Math.floor(n/60)+"分 "+pad(n%60)+"秒" : n+"秒";
}
function elem(tag,content,cls="") {
  const e=document.createElement(tag);
  if(content != null) e.textContent=content;
  if(cls) e.className=cls;
  return e;
}
const stateLabel = {
  running:"运行中", starting:"启动中", waiting_input:"等我处理", queued:"排队中",
  pause_requested:"暂停中", paused:"已暂停", completed:"已完成", ended:"已结束", failed:"失败",
  uncertain:"待确认", interrupted:"中断", canceled:"取消", cancelled:"取消"
};
const stageLabel = {
  start:"开始处理", tool:"工具调用", edit:"编辑文件", command:"执行命令", search:"查阅资料",
  parallel:"并行处理", step:"已完成操作", checkpoint:"保存进度", work:"处理中",
  context:"整理上下文", message:"更新答复", waiting_input:"等待输入", pause_requested:"请求暂停",
  model:"模型处理", plan:"规划中", direct:"直连"
};
const ended = new Set(["completed","ended","failed","interrupted","cancelled","canceled"]);
let model=null, view="home", filter="active", online=false, request=null;
const expanded = new Set();
const events = {edit:"文件操作结束",command:"命令结束",tool:"工具调用结束",search:"查询结束",
  parallel:"协作步骤结束",checkpoint:"已保存检查点",step:"任务事件已结束",start:"任务启动",waiting_input:"等待输入",pause_requested:"请求暂停"};
let backoff=0, next=0, synced=0, compact=false, refreshSec=5, receivedWall=0;
const age = () => Math.max(performance.now()-synced,Date.now()-receivedWall);
const currentTime = () => model.now + (online ? Math.floor((performance.now()-synced)/1000) : 0);
const group = s => s==="paused"?"paused":ended.has(s)?"ended":"active";
function stat(label,value,cls) {
  const block=elem("div",null,"stat");
  block.append(elem("b",value,cls),elem("span",label));
  return block;
}
function jobRow(j,full=false) {
  const node=elem("article",null,"job");
  const status=online?j.state:"offline";
  const tone=status==="running"||status==="completed"?"mint":status==="failed"?"bad":
    ["uncertain","waiting_input","pause_requested"].includes(status)?"warn":"sky";
  const head=elem("div",null,"jobhead");
  const label=j.source==="codex"?"对话":"后台";
  head.append(elem("b",j.name||"未命名任务"),elem("span",online?stateLabel[j.state]:"上次 · "+stateLabel[j.state],tone));
  const stage=elem("div",null,"stage");
  const phase= j.state==="uncertain" ? "暂未收到新活动" : j.state==="running" ?
    stageLabel[j.phase]||"处理中" : j.state==="waiting_input" ? "请回到对话处理" :
    j.state==="starting"?"启动任务":j.state==="pause_requested"?"等待暂停回执":
    (j.state==="queued"?"进入队列 ":j.state==="paused"?"暂停于 ":"结束于 ")+clock(j.ended||j.last);
  stage.append(elem("span",label,"from"),elem("span",phase),elem("span",j.steps+(j.source==="codex"?" 次工具操作":" 项事件")));
  if(j.state==="running" || j.state==="starting") {
    const t=elem("time");
    t.dataset.since=j.started;
    stage.append(t);
  }
  node.append(head,stage);
  if(full) {
    const details = [];
    if(j.state!=="queued") details.push("开始 "+clock(j.started,true));
    if(j.state==="running"||j.state==="uncertain") details.push("最近活动 "+clock(j.last,true));
    if(j.ended && j.ended>=j.started) details.push("历时 "+elapsed(j.ended-j.started));
    if(j.source==="hub") {
      details.push("检查点 "+j.checks);
      if(j.checkpoint)details.push("上次保存 "+clock(j.checkpoint,true));
    }
    node.append(elem("div",details.join(" · "),"small"));
    if(j.history?.length) {
      const history=elem("details",null,"history");
      history.open=expanded.has(j.key);
      history.append(elem("summary","最近进展"));
      for(const row of j.history) {
        const line=elem("div",null,"history-line");
        const title=j.source==="hub" && row.phase==="command"?"命令启动":events[row.phase]||"状态更新";
        line.append(elem("time",clock(row.at)),elem("span",title));
        history.append(line);
      }
      history.ontoggle=()=>{
        if(history.isConnected) {
          if(history.open) expanded.add(j.key);
          else expanded.delete(j.key);
        }
      };
      node.append(history);
    }
  }
  return node;
}
function updateJobs(container,rows,full){
  const list=id(container);
  const before=new Map([...list.children].map(el=>[el.dataset.key,el]));
  const focus=document.activeElement?.closest(".job");
  const key=focus&&list.contains(focus)?focus.dataset.key:null;
  let i=0;
  for(const item of rows){
    const old=before.get(item.key);
    const sig=JSON.stringify([online,item]);
    let row=old;
    if(!old||old.snapshot!==sig){
      row=jobRow(item,full);
      row.dataset.key=item.key;
      row.snapshot=sig;
      if(old){
        row.classList.add("advanced");
        old.replaceWith(row);
      }
    }
    if(list.children[i]!==row)list.insertBefore(row,list.children[i]||null);
    i++;
  }
  while(list.children.length>rows.length)list.lastElementChild.remove();
  if(key&&!document.activeElement?.closest(".job")){
    [...list.children].find(row=>row.dataset.key===key)?.querySelector("summary")?.focus({preventScroll:true});
  }
}
function showJobs() {
  const {counts:c,items,missing,truncated}=model.jobs;
  const disabled = !model.jobs.enabled || model.jobs.unavailable;
  const count = n => !online||disabled ? "—" : n||0;
  id("totals").replaceChildren(
    stat("运行中",count((c.running||0)+(c.starting||0)),"mint"),
    stat("等我处理",count(c.waiting_input),c.waiting_input?"warn":""),
    stat("排队",count(c.queued),"sky"),
    stat("待确认",count((c.uncertain||0)+(c.pause_requested||0)),"lilac"));
  const active=online?items.filter(j=>group(j.state)==="active"):[];
  const shown=compact?1:2;
  updateJobs("focus",active.slice(0,shown),false);
  if(!active.length) id("focus").append(elem("div",!online?"任务进度待同步":!model.jobs.enabled?"任务共享未启用":disabled?"暂时读不到进度":missing.length?"可用来源中没有进行中的任务":"暂时没有进行中的任务","empty"));
  const remaining=Object.entries(c).filter(([s])=>group(s)==="active").reduce((total,entry)=>total+entry[1],0)-shown;
  if(online&&remaining>0){
    const more=elem("button","还有 "+remaining+" 项，点全部进度查看 ›","empty");
    more.onclick=()=>id("all").click();
    id("focus").append(more);
  }
  const selected=!online&&filter==="active"?[]:items.filter(j=>group(j.state)===filter);
  updateJobs("job-list",selected,true);
  if(!selected.length) id("job-list").append(elem("div",!online?"等待重新同步任务状态":!model.jobs.enabled?"任务共享未启用，启动时可选 --tasks":disabled?"数据源暂不可用":"暂无此类记录","empty"));
  id("job-count").textContent=(online?"":"上次同步 · ")+"显示 "+selected.length+" 项 · 进度采样 "+clock(model.jobs.at)+(truncated?" · 优先显示最近 30 项":"");
  updateTimers();
}
function resetCountdown(now){
  const desk=model?.desktop, card=id("next-reset");
  card.hidden=true;
  if(!desk||desk.paused||!online||compact||view!=="home")return;
  let soon;
  for(const [key,name] of [["chatgpt","ChatGPT"],["gemini","Gemini"]]){
    const row=desk.providers[key];
    if(!row||row.stale||!row.measured||now-row.measured>=900)continue;
    for(const [period,caption] of [["five","5 小时"],["week","周"]]){
      const w=row.windows[period];
      if(!w.stale&&number(w.reset)&&w.reset>now&&(!soon||w.reset<soon.at))
        soon={at:w.reset,label:name+" · "+caption+"额度"};
    }
  }
  if(!soon)return;
  const mins=Math.ceil((soon.at-now)/60);
  const hours=Math.floor(mins/60);
  const left=hours>=24?Math.floor(hours/24)+" 天 "+hours%24+" 小时":hours?hours+" 小时 "+mins%60+" 分":mins+" 分钟";
  id("next-window").textContent=soon.label;
  id("time-left").textContent=left+"后重置";
  card.hidden=false;
}
function updateTimers() {
  if(!model) return;
  const now=currentTime();
  if(!id("next-reset").hidden)resetCountdown(now);
  nodes("time[data-since]").forEach(el=>el.textContent=elapsed(now-Number(el.dataset.since)));
}
function price(n,unit="¥") {
  if(!number(n))return "—";
  if(!unit)unit="";
  const prefix=({USD:"$",CNY:"¥",EUR:"€",GBP:"£"})[unit]||unit;
  const v=Math.abs(n);
  return (n<0?"−":"")+(v>0&&v<.01?"<":"")+prefix+(v>0 && v<0.01 ? 0.01 : v).toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2});
}
// Calendar dates come from account/usage/read. Read them in UTC to keep the same day on every device.
let startPoint=0, endPoint=0;
const ranges={day:14,week:12,cumulative:52};
let chartMode="day", calendar=null, points=[], cursor=0, latest=0, plotWidth=0, chartStamp="";
const compactCount=v=>number(v)?new Intl.NumberFormat("en",{notation:"compact",maximumFractionDigits:2}).format(v):"—";
const dayDate=i=>new Date(calendar.start+i*86400000).toISOString().slice(0,10);
const md=date=>date.slice(5).replace("-","/");
function shape(parent,tag,attrs,label){
  const el=document.createElementNS("http://www.w3.org/2000/svg",tag);
  for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);
  if(label!==undefined)el.textContent=label;
  parent.append(el);
  return el;
}
function drawLine(svg,values,x,y,base,fill,color){
  const defs=shape(svg,"defs",{});
  const grad=shape(defs,"linearGradient",{id:fill,x1:"0",x2:"0",y1:"0",y2:"1"});
  shape(grad,"stop",{offset:"0%","stop-color":color,"stop-opacity":".27"});
  shape(grad,"stop",{offset:"100%","stop-color":color,"stop-opacity":".015"});
  // Each gap starts a new segment so a missing day never looks like a zero.
  let segment=[];
  function flush(){
    if(segment.length>1){
      shape(svg,"path",{d:"M"+segment.join(" L")+" V"+base+" H"+segment[0].split(" ")[0]+" Z",fill:"url(#"+fill+")"});
      shape(svg,"path",{d:"M"+segment.join(" L"),stroke:color,"stroke-width":2.3,"stroke-linecap":"round","stroke-linejoin":"round",fill:"none"});
    }else if(segment.length===1){
      const [cx,cy]=segment[0].split(" ");
      shape(svg,"circle",{cx,cy,r:2.6,fill:color});
    }
    segment=[];
  }
  values.forEach((v,i)=>{
    if(number(v))segment.push(x(i).toFixed(2)+" "+y(v).toFixed(2));
    else flush();
  });
  flush();
}
function selectPoint(index){
  cursor=Math.min(latest,Math.max(0,index));
  if(cursor<startPoint||cursor>endPoint){drawChart();return;}
  const plot=id("plot");
  const daily=chartMode==="day", first=daily?cursor:cursor*7;
  const end=daily?cursor:Math.min(first+6,calendar.last);
  const stamp=daily?dayDate(first):chartMode==="week"?md(dayDate(first))+" – "+md(dayDate(end)):"截至 "+dayDate(end);
  const val=number(points[cursor])?countText(points[cursor]):"未报告";
  id("point-value").textContent=val;
  id("point-label").textContent=stamp+" · "+({day:"当日",week:"当周",cumulative:"累计"})[chartMode]+" Token";
  plot.setAttribute("aria-valuenow",cursor+1);
  plot.setAttribute("aria-valuemax",latest+1);
  plot.setAttribute("aria-valuetext",stamp+" "+val+" Token");
  id("prev-point").disabled=cursor===0;
  id("next-point").disabled=cursor===latest;
  id("latest-point").disabled=cursor===latest;
  const focus=plot.querySelector(".picked"), dot=plot.querySelector(".dot");
  if(focus)focus.setAttribute("transform","translate("+focus.dataset.step*(cursor-startPoint)+" 0)");
  if(dot){
    const v=points[cursor];
    dot.setAttribute("visibility",number(v)?"visible":"hidden");
    if(number(v))dot.setAttribute("cy",Number(dot.dataset.base)-v*dot.dataset.scale);
  }
}
function drawChart(){
  const plot=id("plot");
  if(!calendar||!plot.clientWidth)return;
  plotWidth=plot.clientWidth;
  const daily=chartMode==="day", duration=ranges[chartMode];
  startPoint=Math.max(0,latest+1-duration*(1+Math.floor((latest-cursor)/duration)));
  endPoint=latest-duration*Math.floor((latest-cursor)/duration);
  const slice=calendar.days.slice(daily?startPoint:startPoint*7,daily?endPoint+1:Math.min(calendar.last+1,(endPoint+1)*7));
  const known=slice.filter(number);
  const total=known.reduce((a,b)=>a+b,0);
  const safe=known.length>0&&Number.isSafeInteger(total);
  id("range-stats").replaceChildren(
    stat("区间合计",safe?compactCount(total):"—","mint"),
    stat("日均 · "+known.length+" 天",safe?compactCount(Math.round(total/known.length)):"—","sky"),
    stat("单日峰值",known.length?compactCount(Math.max(...known)):"—","lilac"));
  const values=points.slice(startPoint,endPoint+1);
  const max=Math.max(4,...values.filter(number));
  const unit=10**Math.floor(Math.log10(max));
  const peak=[1,1.5,2,2.5,3,4,5,6,8,10].find(n=>n*unit>=max)*unit;
  const left=48, top=14, bottom=plotWidth>470?190:152, right=plotWidth-14;
  const step=(right-left)/Math.max(1,values.length-1);
  const x=i=>left+step*i, scale=(bottom-top)/peak, y=n=>bottom-n*scale;
  const color=chartMode==="cumulative"?"#acaaff":chartMode==="week"?"#81c9ff":"#62e2bb";
  const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
  svg.setAttribute("viewBox","0 0 "+plotWidth+" "+(bottom+29));
  svg.setAttribute("aria-hidden","true");
  for(let i=0;i<=4;i++){
    const value=peak*i/4,at=y(value);
    shape(svg,"path",{d:"M"+left+" "+at+"H"+right,class:"grid-line"});
    shape(svg,"text",{x:left-9,y:at+3,"text-anchor":"end",class:"tick"},compactCount(value));
  }
  const ticks=Math.min(values.length,plotWidth>570?7:plotWidth>390?5:4);
  for(let i=0;i<ticks;i++){
    const index=Math.round(i*(values.length-1)/Math.max(ticks-1,1));
    const at=(startPoint+index)*(daily?1:7);
    shape(svg,"text",{x:x(index),y:bottom+21,"text-anchor":"middle",class:"tick"},md(dayDate(daily||chartMode==="week"?at:Math.min(at+6,calendar.last))));
  }
  drawLine(svg,values,x,y,bottom,"history-fill",color);
  if(values.length<=30)values.forEach((n,i)=>{
    if(number(n))shape(svg,"circle",{cx:x(i),cy:y(n),r:2.6,fill:"#132536",stroke:color,"stroke-width":1.4});
  });
  const focus=shape(svg,"g",{class:"picked","data-step":step});
  shape(focus,"path",{d:"M"+left+" "+top+"V"+bottom,stroke:color,"stroke-dasharray":"3 4","stroke-opacity":".7"});
  shape(focus,"circle",{cx:left,r:5,fill:color,stroke:"#f5fdff","stroke-width":2,class:"dot","data-base":bottom,"data-scale":scale});
  plot.replaceChildren(svg);
  const from=dayDate(startPoint*(daily?1:7)), until=dayDate(daily?endPoint:Math.min(endPoint*7+6,calendar.last));
  id("chart-note").textContent=md(from)+" – "+md(until)+(known.length<slice.length?" · 缺报留空":"");
  const locate=e=>{
    const r=svg.getBoundingClientRect(), rel=e.clientX-r.left-left;
    if(rel< -10||rel>right-left+10||e.clientY-r.top>bottom+8)return;
    selectPoint(Math.min(endPoint,startPoint+Math.max(0,Math.round(rel/step))));
  };
  svg.onpointerdown=locate;
  svg.onpointermove=e=>{if(e.pointerType==="mouse"||e.buttons)locate(e)};
  selectPoint(cursor);
}
function period(mode){
  chartMode=mode;
  for(const btn of nodes("[data-period]"))btn.setAttribute("aria-pressed",String(mode===btn.dataset.period));
  if(!calendar)return;
  points=mode==="day"?calendar.days:calendar[mode];
  latest=mode==="day"?calendar.last:Math.floor(calendar.last/7);
  cursor=latest;
  const period=id("chart-window"), daily=mode==="day";
  period.replaceChildren(...(daily?[7,14,30,90,364]:[12,26,52]).map(n=>new Option(n===364?"52 周":n+(daily?" 天":" 周"),String(n))));
  period.value=String(ranges[mode]);
  drawChart();
}
function trends(t){
  const c=t?.calendar;
  const panel=id("trends");
  const valid=c&&Array.isArray(c.days)&&c.days.length===364&&Number.isFinite(Date.parse(c.first+"T00:00:00Z"))&&c.days.some(number);
  panel.hidden=!valid;
  id("open-chart").hidden=!valid;
  if(!valid){
    calendar=null;chartStamp="";points=[];plotWidth=0;
    for(const k of ["spark","plot","point-value","point-label","chart-note","range-stats"])id(k).replaceChildren();
    return;
  }
  const key=JSON.stringify(c);
  if(key===chartStamp){
    if(view==="usage"&&plotWidth!==id("plot").clientWidth)drawChart();
    return;
  }
  chartStamp=key;plotWidth=0;
  const days=c.days,week=[],cumulative=[];
  let sum=0,last=days.length-1;
  while(!number(days[last]))last--;
  for(let i=0;i<days.length;i+=7){
    const part=days.slice(i,i+7).filter(number);
    const n=part.reduce((x,y)=>x+y,0);
    sum+=n;
    week.push(part.length&&Number.isSafeInteger(n)?n:null);
    cumulative.push(part.length&&Number.isSafeInteger(sum)?sum:null);
  }
  calendar={start:Date.parse(c.first+"T00:00:00Z"),days,week,cumulative,last};
  const spark=id("spark");spark.replaceChildren();
  const trail=days.slice(Math.max(0,last-27),last+1);
  const max=Math.max(1,...trail.filter(number));
  const svg=shape(spark,"svg",{viewBox:"0 0 280 44",preserveAspectRatio:"none"});
  const x=i=>4+(28-trail.length+i)*10, y=n=>40-n*35/max;
  drawLine(svg,trail,x,y,41,"brief-fill","#6adcbc");
  shape(svg,"circle",{cx:x(trail.length-1),cy:y(trail[trail.length-1]),r:3.1,fill:"#a7ffe1"});
  period(chartMode);
}
for(const b of nodes("[data-period]"))b.onclick=()=>period(b.dataset.period);
id("plot").onkeydown=e=>{
  if(!calendar)return;
  const delta=1;
  const index={ArrowLeft:cursor-delta,ArrowRight:cursor+delta,ArrowUp:cursor-1,ArrowDown:cursor+1,Home:0,End:latest,PageUp:cursor-ranges[chartMode],PageDown:cursor+ranges[chartMode]}[e.key];
  if(number(index)){e.preventDefault();selectPoint(index);}
};
id("chart-window").onchange=e=>{ranges[chartMode]=Number(e.target.value);drawChart();};
id("prev-point").onclick=()=>selectPoint(cursor-1);
id("next-point").onclick=()=>selectPoint(cursor+1);
id("latest-point").onclick=()=>selectPoint(latest);
id("open-chart").onclick=()=>{switchView("usage");id("trends").scrollIntoView({block:"nearest"});};
if(typeof ResizeObserver==="function")new ResizeObserver(()=>{
  if(calendar&&id("plot").clientWidth!==plotWidth)drawChart();
}).observe(id("plot"));
function gptUsage(desk) {
  const a=desk?.activity, t=a?.tokens;
  const card=id("token-summary");
  card.hidden=!a||desk.paused;
  trends(card.hidden?null:t);
  if(card.hidden){
    id("token-digest").replaceChildren();
    id("model-route").replaceChildren();
    id("account-usage").replaceChildren();return;
  }
  const route=a.reportedModel
    ?(a.sampledModel&&a.sampledModel!==a.reportedModel?a.sampledModel+" → ":"")+a.reportedModel
    :"未报告"+(a.sampledModel?" · 采样 "+a.sampledModel:"");
  const stamp=t?.date?md(t.date):"";
  const start=t?.weekStart?md(t.weekStart):"";
  const values=[["日 "+stamp,t?.day],["周 "+start,t?.week],
    number(t?.cumulative)?["累计 52 周",t.cumulative]:["账号总计",t?.lifetime]];
  id("token-digest").replaceChildren(...values.map(([label,v])=>stat(label,compactCount(v),"")));
  id("model-route").textContent="GPT 实际路由  "+route;
  detailRows("account-usage",[
    ["GPT 实际路由",route,a.reportedModel?"mint":""],
    ["Token · 日"+(stamp?" "+stamp:""),countText(t?.day)],
    ["周"+(start?" "+start+"–"+stamp:""),countText(t?.week)],
    ["累计 · 52 周",countText(t?.cumulative)],
    ["账号总计",countText(t?.lifetime)]]);
}
function detailRows(target,rows){
  id(target).replaceChildren(...rows.map(([label,value,color])=>{
    const row=elem("div",null,"value-row");
    row.append(elem("span",label),elem("b",value||"—",color));
    return row;
  }));
}
function amountBox(label,value,sub,cls) {
  const box=elem("div");
  box.append(elem("small",label),elem("b",value,cls),elem("small",sub));
  return box;
}
// Original monoline badges. Local artwork and filesystem paths never leave the host.
const glyphs={
  chatgpt:"M6 5h12a3 3 0 0 1 3 3v7a3 3 0 0 1-3 3h-7l-5 3v-3a3 3 0 0 1-3-3V8a3 3 0 0 1 3-3ZM8 10h8M8 14h5",
  gemini:"M11 2C12 9 14 11 21 12C14 13 12 15 11 22C10 15 8 13 1 12C8 11 10 9 11 2ZM19 2v5M16.5 4.5h5",
  ollama:"M6 5h12v14H6ZM9 2v3m6-3v3M9 19v3m6-3v3M3 9h3m-3 6h3m12-6h3m-3 6h3M10 10h4v4h-4Z",
  deepseek:"M3 7c2-3 4-3 7 0s5 3 8 0l3-3M3 12c2-3 4-3 7 0s5 3 8 0l3-3M3 17c2-3 4-3 7 0s5 3 8 0l3-3"
};
function icon(code) {
  const ns="http://www.w3.org/2000/svg", box=elem("span",null,"symbol");
  box.setAttribute("aria-hidden","true");
  const svg=document.createElementNS(ns,"svg"), path=document.createElementNS(ns,"path");
  svg.setAttribute("viewBox","0 0 24 24");
  path.setAttribute("d",glyphs[code]);
  svg.append(path);box.append(svg);
  return box;
}
function details(desk,ready) {
  const bank=desk.banked, now=currentTime();
  const reported=bank?.status==="ok"&&Number.isSafeInteger(bank.count)&&bank.count>=0;
  const stale=bank?.status==="stale"||reported&&(!online||!number(bank.measured)||now>(bank.validUntil||bank.measured+150)||bank.measured>now||bank.expiresAt&&bank.expiresAt<=now);
  const count=desk.paused?"已暂停":stale?"待更新":reported?bank.count+" 次":"未报告";
  const valid=reported&&!stale&&!desk.paused;
  const expiry=valid&&bank.expiresAt?clock(bank.expiresAt,true):"";
  const tone=valid&&bank.count?"mint":stale?"warn":"";
  const badge=id("bank-count");
  badge.textContent=count+(expiry&&!compact?" · "+expiry+" 到期":"");
  badge.className=tone;

  const p=desk.providers, wallet=desk.wallet;
  const time=row=>row.measured?clock(row.measured,true):"未报告";
  const periods=row=>["week","five"].map((key,i)=>{
    const window=row.windows[key];
    const old=row.stale||window.stale||!online||window.reset&&window.reset<=now;
    const left=old?"待更新":desk.paused?"已暂停":pct(window.left);
    return [i?"5 小时":"本周",left+(window.reset&&!old?" · "+clock(window.reset,true)+" 重置":"")];
  });
  id("chat-plan").textContent=p.chatgpt.plan||"未报告";
  id("gem-plan").textContent=p.gemini.plan||"未报告";
  detailRows("chat-lines",[["可用重置槽 · Banked Reset",count,tone],
    ...(expiry?[["最近到期",expiry]]:[]),["采样时间",time(p.chatgpt)],...periods(p.chatgpt)]);
  detailRows("gem-lines",[["采样时间",time(p.gemini)],...periods(p.gemini)]);
  detailRows("local-lines",[["服务状态",ready],["采样时间",time(p.ollama)]]);
  const panel=id("billing");
  panel.replaceChildren();
  id("balance-details").hidden=!wallet;
  if(wallet){
    const source=wallet.measured?clock(wallet.measured,true):"时间未提供";
    id("wallet-time").textContent=source;
    const values=[["OpenAI API",wallet.api_usd,"$"],["DeepSeek",wallet.deepseek_cny,"¥"],
                  ["今日费用",wallet.today_cny,"¥"],["本月费用",wallet.month_cny,"¥"]];
    panel.classList.add("money");
    for(const [label,amount,unit] of values.slice(0,2)){
      if(number(amount))panel.append(amountBox(label,price(amount,unit),"本机文件 · "+source,"sky"));
    }
    detailRows("wallet-lines",values.filter(([,v])=>number(v)).map(([label,v,unit])=>[label,price(v,unit)]));
  }
}
const countText=n=>number(n)?n.toLocaleString("zh-CN"):"—";
function showQuota() {
  const desk=model.desktop, p=desk.providers;
  const chat=p.chatgpt,gem=p.gemini,local=p.ollama;
  const names={ollama:"Ollama",gemini:"Gemini",chatgpt:"ChatGPT",deepseek:"DeepSeek"};
  const old=x=>x.stale||!x.measured||currentTime()-x.measured>=900;
  const value=x=>desk.paused?"已暂停":old(x)?"待更新":number(x.left)?pct(x.left):"待查";
  const ready=old(local)?"待更新":local.ready===true?"已就绪":local.ready===false?"离线":"未报告";
  const cards=[
    ["chatgpt",value(chat),chat.plan||"订阅额度"],
    ["gemini",value(gem),gem.plan||"订阅额度"],
    ["ollama",ready,"本机服务"]
  ];
  if(number(desk.wallet?.deepseek_cny))cards.push(["deepseek",price(desk.wallet.deepseek_cny),"本机文件"]);
  const providers=id("providers");
  providers.classList.toggle("four",cards.length===4);
  if(cards.length<4)providers.querySelector(".deepseek")?.remove();
  for(const [code,big,sub] of cards){
    let box=id("providers").querySelector("."+code);
    if(!box){
      box=elem("article",null,"provider "+code);
      const image=icon(code);
      box.append(image,elem("h3",names[code]),elem("b"),elem("small"));
      id("providers").append(box);
    }
    const valueNode=box.querySelector("b");
    valueNode.textContent=big;
    valueNode.classList.toggle("word",/[^\d.%]/.test(big));
    box.querySelector("small").textContent=sub;
  }
  resetCountdown(currentTime());
  const win = id("windows");
  win.replaceChildren(elem("span","重置时间","small"),elem("small","本周剩余"),elem("small","5 小时剩余"));
  for(const [source,style] of [["gemini","lilac"],["chatgpt","mint"]]) {
    const info=p[source];
    win.append(elem("b",names[source],style));
    for(const duration of ["week","five"]) {
      const period=info.windows[duration], row=elem("div",null,"limit");
      const stale=period.stale || (number(period.left) && (old(info)||(period.reset && period.reset<=currentTime())));
      row.append(elem("strong",stale?"—":pct(period.left)),elem("em",stale?"待更新":period.reset?clock(period.reset,true):"未报告"));
      win.append(row);
    }
  }
  details(desk,ready);
  const recent=[gem.measured,chat.measured].filter(Boolean);
  id("quota-time").textContent=desk.paused?"已暂停":desk.refreshing?"桌面刷新中":recent.length?"采样 "+clock(Math.min(...recent)):"等待额度";
  id("quota-info").textContent=desk.wallet?"金额来自本机数字文件，时间以来源为准。":"";
  const act=desk.activity;
  id("speed").textContent=desk.paused?"已暂停":act?fmt(act.rate," tok/s"):"暂无采样";
  const metrics=id("metrics");
  metrics.replaceChildren();
  if(!act) {metrics.append(elem("p","性能采样未启用或暂不可读","small"));return;}
  const stats=elem("div",null,"stats");
  stats.append(stat("缓存命中",pct(act.cache),"mint"),stat("上下文",pct(act.context),"sky"),stat("完成轮次",fmt(act.rounds),"lilac"));
  metrics.append(stats);
  const recentRates=act.recent.filter(number);
  const times=(act.durations||[]).filter(number);
  const mean=times.length?times.reduce((total,n)=>total+n,0)/times.length:null;
  const summary=elem("div");
  summary.id="performance-details";
  metrics.append(summary);
  detailRows(summary.id,[["近期峰值",recentRates.length?fmt(Math.max(...recentRates)," tok/s"):"—"],
     ["近期平均用时",elapsed(mean)],["上下文用量",countText(act.used)+" / "+countText(act.limit)+" tok"]]);
  if(recentRates.length>=2) {
    const ns="http://www.w3.org/2000/svg";
    const svg=document.createElementNS(ns,"svg");
    svg.setAttribute("viewBox","0 0 300 52");
    svg.setAttribute("preserveAspectRatio","none");
    svg.setAttribute("aria-label","近期完整轮次吞吐变化");
    const curve=document.createElementNS(ns,"path");
    const peak=Math.max(...recentRates,1);
    let line="",nextPoint="M";
    act.recent.forEach((n,i)=>{
      if(!number(n)){nextPoint="M";return;}
      line+=nextPoint+(5+290*i/(act.recent.length-1))+" "+(46-40*n/peak);
      nextPoint="L";
    });
    curve.setAttribute("d",line);curve.setAttribute("fill","none");curve.setAttribute("stroke","#83e8ca");curve.setAttribute("stroke-width","2");
    svg.append(curve);metrics.append(svg);
  }
  metrics.append(elem("p",(act.active?"当前轮次 ":"上轮 ")+elapsed(act.duration)+" · 工具用时 "+elapsed(act.tools)+" · 输出 "+fmt(act.output," tok"),"small"));
}
function render() {
  id("loading").hidden=!!model||view==="setup";
  id("home").hidden=!model||view!=="home";
  id("usage").hidden=!model?.desktop||view!=="usage";
  id("process").hidden=!model||view!=="process";
  id("setup").hidden=view!=="setup";
  id("compact").hidden=view!=="home";
  id("monitor").classList.toggle("online",online);
  id("monitor").classList.toggle("offline",!online);
  id("monitor").classList.toggle("compact",compact);
  id("compact").setAttribute("aria-pressed",String(compact));
  id("compact").textContent=compact?"展开":"精简";
  for(const b of nodes("[data-view]"))b.setAttribute("aria-pressed",String(b.dataset.view===view));
  for(const b of nodes("[data-state]"))b.setAttribute("aria-pressed",String(b.dataset.state===filter));
  let notices=[];
  if(!online) notices.push(model?"连接已断开，下方是上次同步的快照。":"暂时无法同步，请检查私网连接和电脑端服务。");
  if(model) {
    id("sample-note").hidden=!model.demo;
    if(!model.desktop && online)notices.push("桌面额度暂未更新，任务进度仍在同步。");
    if(model.desktop?.paused)notices.push("云额度查询已关闭，本机状态仍可更新。");
    if(model.jobs.missing.length)notices.push(model.jobs.missing.map(k=>k==="hub"?"后台任务":"对话进度").join("、")+"暂不可读。");
    const state=online?(model.desktop?"桌面在线":"进度在线"):"已断开";
    id("connection").textContent=state+" · "+clock(model.desktop?.at||model.jobs.at);
    showJobs();
    document.querySelector(".wallet").hidden=!model.desktop;
    id("performance").hidden=!model.desktop;
    gptUsage(model.desktop);
    if(model.desktop)showQuota();
  } else {
    id("connection").textContent="未连接";
    id("loading").textContent="等待桌面恢复连接";
  }
  id("warning").hidden=!notices.length;
  id("warning").textContent=notices.join(" ");
  id("interval").textContent=online?"前台每 "+refreshSec+" 秒同步":refreshSec+" 秒后重连";
  if(view==="setup") id("interval").textContent="仅同步已有采样";
}
async function sync() {
  if(document.hidden||request) return;
  clearTimeout(next);
  const ctl=new AbortController();
  request=ctl; id("refresh").disabled=true;
  const timeout=setTimeout(()=>ctl.abort(),6500);
  try {
    const response=await fetch("/api/status",{cache:"no-store",credentials:"omit",redirect:"error",headers:{"X-Quota-View":"1"},signal:ctl.signal});
    if(!response.ok)throw Error();
    const data=await response.json();
    const fresh=at=>number(at)&&data.now-at<15&&data.now-at>=-4;
    if(data.version!==2||!number(data.now)||!Array.isArray(data.jobs?.items)||!fresh(data.jobs.at))throw Error();
    if(!data.desktop?.providers||!fresh(data.desktop.at))data.desktop=null;
    if(!data.desktop && data.jobs.missing.length===2)throw Error();
    if(request!==ctl) return;
    model=data; online=true; synced=performance.now(); receivedWall=Date.now(); backoff=0;
    const active=data.jobs.counts.running||data.jobs.counts.starting;
    refreshSec=view==="process"||(view==="home"&&active)?3:5;
  } catch {
    if(request!==ctl)return;
    online=false;refreshSec=Math.min(30,5*2**Math.min(3,backoff++));
  } finally {
    clearTimeout(timeout);
    if(request===ctl) {
      request=null; id("refresh").disabled=false;
      next=setTimeout(sync,refreshSec*1000);
      render();
    }
  }
}
function interrupt(){
  clearTimeout(next);next=0;
  if(request){request.abort();request=null;}
  id("refresh").disabled=false;
}
function switchView(name){
  const returning=view!==name&&(name==="home"||name==="process");
  view=name;
  if(returning&&model&&age()>2000)resumePage();
  render();
  if(view==="setup"){
    if(location.protocol==="https:") prepareWidget();
    else{
      id("copy").disabled=true;
      id("copy").textContent="仅在本人的私网 HTTPS 页面可复制";
      id("copy-state").textContent="启动时加 --tailscale，再用 Safari 打开终端显示的地址。";
    }
  }
}
function fromLink(){
  const key=location.hash.slice(1);
  if(key==="performance"){
    compact=false;
    id("performance").open=true;
    switchView("home");
  }else if(["process","setup","usage","home"].includes(key))switchView(key);
}
window.addEventListener("hashchange",fromLink);
id("refresh").onclick=sync;
id("all").onclick=()=>{filter="active";switchView("process")};
nodes("[data-view]").forEach(b=>b.onclick=()=>switchView(b.dataset.view));
nodes("[data-state]").forEach(b=>b.onclick=()=>{filter=b.dataset.state;render()});
id("compact").onclick=()=>{
  compact=!compact;
  try{localStorage.setItem("quota-compact",compact?"1":"0")}catch{}
  render();
};
// Safari needs the clipboard call inside the original tap, before any network await.
let widgetSource="";
async function prepareWidget(){
  const button=id("copy"), tip=id("copy-state");
  if(widgetSource||button.disabled)return;
  button.disabled=true;
  button.textContent="正在准备脚本…";
  tip.textContent="";
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),9000);
  try {
    const response=await fetch("/widget.js",{cache:"no-store",credentials:"omit",redirect:"error",signal:controller.signal});
    if(!response.ok) throw Error();
    const js=await response.text();
    if(!js.includes(location.origin))throw Error();
    widgetSource=js;
    button.textContent="复制通用小组件脚本";
  } catch {
    button.textContent="重新加载脚本";
    tip.textContent="读取失败，请检查连接后重试。";
  } finally {
    clearTimeout(timer);
    button.disabled=false;
  }
}
id("copy").onclick=async()=>{
  const tip=id("copy-state"), source=id("source");
  if(location.protocol!=="https:"){tip.textContent="请先用手机打开私网 HTTPS 入口。";return;}
  if(!widgetSource)return prepareWidget();
  try {
    await navigator.clipboard.writeText(widgetSource);
    tip.textContent="已复制，打开 Scriptable 粘贴运行。";
    source.hidden=true;
  } catch {
    source.value=widgetSource;
    source.hidden=false;
    source.focus();
    source.select();
    tip.textContent="请长按下方脚本全选复制。";
  }
};
document.addEventListener("visibilitychange",()=>{
  if(document.hidden){interrupt();return;}
  if(model && age()>5000){online=false;render();}
  sync();
});
window.addEventListener("offline",()=>{interrupt();online=false;refreshSec=5;render();next=setTimeout(sync,5000)});
window.addEventListener("online",sync);
window.addEventListener("pagehide",interrupt);
function resumePage(){
  if(document.hidden)return;
  if(!model){sync();return;}
  if(age()>10000){interrupt();online=false;render();sync();}
  else if(!request&&(!next||age()>2000))sync();
}
window.addEventListener("pageshow",resumePage);
window.addEventListener("focus",resumePage);
setInterval(()=>{if(document.hidden||!model)return;
  if(online && age()>12000)resumePage();
  if(online)updateTimers();
},1000);
try{compact=localStorage.getItem("quota-compact")==="1"}catch{}
fromLink();
sync();
