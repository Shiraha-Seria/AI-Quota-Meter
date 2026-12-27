// 模型监测 · 自适应刷新 2.4 · MIT 公开版 · iPhone / iPad · 参数留空，或填 任务、用量、性能、轮播。
// 脚本包含本人的私网地址。只读同一台电脑，不存储任务、余额或登录凭据。
const base = "__ORIGIN__";
const meter=new ListWidget();
const padPreview=!config.runsInWidget&&typeof Device!=="undefined"&&Device.isPad?.()&&
  typeof meter.presentExtraLarge==="function"&&parseInt(Device.systemVersion?.()||"15",10)>=15;
const family=padPreview?"extraLarge":config.widgetFamily||"medium";
const mini=family==="small";
const wide=family==="extraLarge"||family==="extraLargePortrait";
const tall=wide||family==="large";
const param=String(args.widgetParameter||"").trim();
const pages=["home","process","usage","performance"];
const rolling=param==="轮播";
let page=0,advance;
if(rolling&&config.runsInWidget){
  // The local cache holds a single page number, never the snapshot or server address.
  try{
    const fm=FileManager.local();
    const path=fm.joinPath(fm.cacheDirectory(),"ai-quota-meter-rotation-"+family+".txt");
    const value=fm.fileExists(path)?fm.readString(path):"0";
    if(/^[0-3]$/.test(value)){
      page=Number(value);
      advance=()=>fm.writeString(path,String((page+1)%pages.length));
    }
  }catch{page=Math.floor(Date.now()/420000)%pages.length;}
}
const key=rolling?pages[page]:param==="任务"?"process":param==="用量"?"usage":param==="性能"?"performance":"home";
const link=route=>base+"/"+(route==="home"?"":"#"+route);
const label=mini?({home:"概览",process:"任务",usage:"用量",performance:"性能"})[key]:
  ({home:"模型监测",process:"执行进度",usage:"用量与余额",performance:"Codex 性能"})[key];
meter.backgroundColor=new Color("#0d1928");
meter.setPadding(mini?8:tall?12:9,mini?10:15,mini?8:tall?12:9,mini?10:15);
meter.url=link(key);
const ink="#edf5ff",sub="#afc5db",mint="#8dedd1",blue="#9dcfff",pink="#e2bbff",amber="#ffce91";
const has=n=>typeof n==="number"&&Number.isFinite(n);
const n=(x,s="")=>has(x)?x+s:"—";
const money=(x,u)=>has(x)?((x<0?"−":"")+(Math.abs(x)>0&&Math.abs(x)<0.01?"<":"")+u+(Math.abs(x)>0&&Math.abs(x)<0.01?0.01:Math.abs(x)).toFixed(2)):"—";
const when=at=>{
  if(!at)return "—";
  const x=new Date(at*1000),pad=t=>String(t).padStart(2,"0");
  return (x.getMonth()+1)+"/"+x.getDate()+" "+pad(x.getHours())+":"+pad(x.getMinutes());
};
function text(box,str,size=12,color=ink,bold=false){
  const t=box.addText(String(str));
  t.font=bold?Font.boldSystemFont(size):Font.systemFont(size);
  t.textColor=new Color(color);
  t.lineLimit=1;
  t.minimumScaleFactor=.75;
  return t;
}
function icon(row,key,side){
  if(typeof SFSymbol==="undefined")return;
  const names={icon:"waveform.path.ecg",chatgpt:"bubble.left.and.bubble.right.fill",gemini:"sparkles",deepseek:"waveform",ollama:"cpu"};
  const symbol=SFSymbol.named(names[key]);
  if(!symbol)return;
  row.centerAlignContent();
  const art=row.addImage(symbol.image);
  art.imageSize=new Size(side,side);
  art.tintColor=new Color(key==="gemini"?pink:key==="chatgpt"?mint:blue);
  row.addSpacer(5);
}
function pair(box,left,right,color=ink,size=12,route){
  const row=box.addStack();
  if(route&&!mini) row.url=link(route);
  const portrait=(/^(ChatGPT|Gemini|DeepSeek|Ollama)(?: |$)/.exec(left)||[])[1];
  if(portrait&&!mini)icon(row,portrait.toLowerCase(),size>=13?17:14);
  text(row,left,size,sub);
  row.addSpacer(6);
  row.addSpacer();
  text(row,right,size,color,true);
}
const top=meter.addStack();
icon(top,"icon",mini?14:18);
const caption=text(top,rolling?["概览","任务","用量","性能"][page]+" "+(page+1)+"/4":label,mini?12:14,ink,true);
top.addSpacer(5);
text(top,"2.4",mini?8:9,sub);
top.addSpacer();
const topPlot=!mini&&!tall&&key!=="process"?top.addStack():null;
if(topPlot)top.addSpacer();
let state;
try{
  if(!/^https:\/\/[a-z0-9.-]+\.ts\.net:8443$/i.test(base))throw Error();
  const query=new Request(base+"/api/status");
  // Build the complete dictionary before passing it to the native request.
  const headers={"X-Quota-View":"1","X-Quota-Widget":wide?"wide-"+key:key,"X-Quota-Widget-Version":"2.4","X-Quota-Launch":config.runsInWidget?"widget":"preview","Cache-Control":"no-cache"};
  if(!wide&&key!=="process")headers["X-Quota-Trend"]="week";
  query.headers=headers;
  query.timeoutInterval=7;
  query.onRedirect=()=>null;
  const result=await query.loadJSON();
  const fresh=t=>has(t)&&result.now-t>=-4&&result.now-t<15;
  if(query.response.statusCode===200&&result.version===2&&result.jobs?.counts&&fresh(result.jobs.at)&&
    (result.desktop===null?result.jobs.missing.length<2:result.desktop?.providers&&fresh(result.desktop.at)))state=result;
}catch{}
// WidgetKit chooses the actual reload. Battery state stays on this device.
function nextRefresh(data) {
  let level=null, charging=false;
  if(typeof Device!=="undefined"){
    try{level=Device.batteryLevel();charging=Device.isCharging()||Device.isFullyCharged();}catch{}
  }
  const low=!charging&&has(level)&&level>=0&&level<=.20;
  const minute=60000;
  if(!data)return (low?60:charging?15:20)*minute;
  const {jobs,desktop:d,now}=data,c=jobs.counts;
  const active=c.running||c.starting||d?.busy||
    (d?.activity?.active&&now-d.activity.at>=0&&now-d.activity.at<180);
  const pending=c.queued||c.pause_requested||c.waiting_input||!d||jobs.missing.length;
  const normal=active?5:pending?10:charging?25:30;
  const floor=low?(level<=.10?30:15):5;
  let delay=(low?(active||pending?floor:60):normal)*minute;
  if(d&&!d.paused){
    const times=[d.banked?.expiresAt];
    for(const model of [d.providers.chatgpt,d.providers.gemini]){
      for(const w of Object.values(model?.windows||{}))if(!w.stale)times.push(w.reset);
    }
    // Leave one collection interval after a reset. Never infer replenishment locally.
    for(const at of times)if(has(at)&&at>now)delay=Math.min(delay,(at-now+75)*1000);
  }
  return Math.max(floor*minute,delay);
}
meter.refreshAfterDate=new Date(Date.now()+nextRefresh(state));
if(!state){
  meter.addSpacer();
  text(meter,"暂时离线",mini?18:22,amber,true);
  text(meter,"检查私网与电脑端",12,sub);
  meter.addSpacer();
  text(meter,"点开重新连接",12,mint);
}else{
  const {desktop:d,jobs,now}=state,c=jobs.counts;
  if(state.demo&&!rolling)caption.text=!tall?"演示 · "+({home:"概览",usage:"用量",process:"任务",performance:"性能"})[key]:"演示 · "+label;
  const active=jobs.items.filter(j=>["waiting_input","running","starting","pause_requested","queued","uncertain"].includes(j.state));
  const running=(c.running||0)+(c.starting||0),waiting=c.waiting_input||0;
  const signals=jobs.unavailable?"进度不可用":running+" 项运行"+(waiting?" · "+waiting+" 项等我处理":jobs.missing.length?" · 部分未连接":c.uncertain?" · "+c.uncertain+" 项待确认":" · "+(c.queued||0)+" 项排队");
  const date=top.addDate(new Date((d?.at||jobs.at)*1000));
  date.applyRelativeStyle();
  date.font=Font.systemFont(10);
  date.textColor=new Color(sub);
  date.lineLimit=1;
  const names={running:"运行中",starting:"启动中",waiting_input:"等我处理",pause_requested:"暂停中",queued:"排队中",uncertain:"待确认",failed:"失败",completed:"已完成",ended:"已结束",paused:"已暂停",interrupted:"中断",cancelled:"取消",canceled:"取消"};
  const p=d?.providers,a=d?.activity,w=d?.wallet;
  const priceApi=money(w?.api_usd,"$"),priceDS=money(w?.deepseek_cny,"¥");
  const local=p?.ollama;
  const localState=local?.measured&&now-local.measured<900?(local.ready?"已就绪":"离线"):"待更新";
  const bank=d?.banked;
  const reported=bank?.status==="ok"&&Number.isSafeInteger(bank.count)&&bank.count>=0;
  const oldBank=bank?.status==="stale"||reported&&(!has(bank.measured)||now>(bank.validUntil||bank.measured+150)||bank.measured>now||bank.expiresAt&&bank.expiresAt<=now);
  const slots=d?.paused?"已暂停":oldBank?"待更新":reported?bank.count+" 次":"未报告";
  function banked(box){
    const expiry=slots.endsWith("次")&&bank.expiresAt&&tall?" · "+when(bank.expiresAt)+" 到期":"";
    pair(box,mini?"重置槽":tall?"可用重置槽":"可用重置槽 · Banked Reset",slots+expiry,oldBank?amber:reported&&!d.paused&&bank.count?mint:sub,tall?12:11,"usage");
  }
  const remaining=item=>!item?"待更新":d.paused?"已暂停":item.stale||!item.measured||now-item.measured>=900?"待更新":n(item.left,"%");
  const title=job=>job?.name||"未命名任务";
  const phase=job=>({edit:"编辑文件",command:"执行命令",tool:"工具调用",checkpoint:"保存进度",search:"查阅资料",parallel:"并行处理",step:"已完成操作"})[job.phase]||"处理中";
  function tasks(box,limit,full){
    if(!jobs.enabled){text(box,"任务共享未开启",mini?11:13,sub);return;}
    const recent=active;
    const brief=jobs.unavailable?signals:running+" 运行 · "+(waiting?waiting+" 等我处理":jobs.missing.length?"来源不全":(c.queued||0)+" 排队");
    text(box,mini?brief:signals,mini?11:15,waiting?amber:mint,true);
    if(!recent.length){box.addSpacer(4);text(box,jobs.missing.length?"进度暂不可用":"暂无进行中任务",13,sub);return;}
    for(const job of recent.slice(0,limit)){
      box.addSpacer(full?6:3);
      const t=box.addStack();
      if(!mini)t.url=link("process");
      text(t,title(job),mini?12:15,ink,true);
      if(!full&&!mini){t.addSpacer(8);t.addSpacer();text(t,names[job.state]||"待确认",11,job.state==="waiting_input"?amber:blue,true);}
      if(full){
        const done=job.source==="codex"?n(job.steps," 次操作"):n(job.checks," 个检查点");
        text(box,(names[job.state]||"待确认")+" · "+done+(job.state==="running"?" · "+phase(job):""),11,sub);
      }
    }
  }
  // Build one local image from the same response. Never let graphics hide the text.
  function graphic(box,width,height,route,draw){
    if(typeof DrawContext==="undefined"||typeof Rect==="undefined")return false;
    let picture;
    try{
      const ctx=new DrawContext();
      ctx.size=new Size(width,height);
      ctx.respectScreenScale=true;
      ctx.opaque=false;
      const fill=(x,y,w,h,color)=>{
        if(w<=0||h<=0)return;
        ctx.setFillColor(new Color(color));
        ctx.fillRect(new Rect(x,y,w,h));
      };
      draw(fill,ctx);
      picture=ctx.getImage();
    }catch{return false;}
    if(!picture)return false;
    const image=box.addImage(picture);
    image.resizable=true;
    image.imageSize=new Size(width,height);
    image.applyFittingContentMode?.();
    if(!mini)image.url=link(route);
    return true;
  }
  function weeklyLine(box){
    const points=a?.weekly||a?.tokens?.trend;
    const slim=mini||!tall;
    if(!Array.isArray(points)||!points.some(has)||d?.paused){
      if(d&&!d.paused&&a)text(box,slim?"趋势待更新":"周 Token · 等待账号数据",10,sub);
      return;
    }
    const width=wide?252:mini?86:tall?153:82;
    const height=wide?57:mini?16:tall?30:20;
    let row=box;
    if(wide){
      const peak=a.tokens?.peak;
      const unit=peak>=1e9?"B":peak>=1e6?"M":peak>=1000?"K":"";
      const scale={B:1e9,M:1e6,K:1000}[unit]||1;
      pair(box,"周 Token · 近 20 周",has(peak)?"峰值 "+Number((peak/scale).toFixed(2))+unit:"",blue,11,"usage");
      box.addSpacer(3);
    }else{
      row=box.addStack();
      row.centerAlignContent();
      text(row,mini?"20周":slim?"Token 20周":"Token · 近 20 周",slim?9:12,blue);
      row.addSpacer(slim?4:8);
      if(!slim)row.addSpacer();
    }
    const ok=graphic(row,width,height,"usage",(fill,ctx)=>{
      const edge=slim?2:4;
      const span=height-2*edge;
      for(const y of [edge,Math.floor(height/2),height-edge])fill(2,y,width-4,1,"#2a4058");
      const path=new Path(),dots=[];
      let connected=false;
      points.forEach((value,i)=>{
        if(!has(value)){connected=false;return;}
        const x=edge+(20-points.length+i)*(width-2*edge)/19;
        const y=height-edge-span*value/100;
        const point=new Point(x,y);
        if(connected)path.addLine(point);else path.move(point);
        connected=true;
        dots.push([x,y]);
      });
      ctx.addPath(path);
      ctx.setStrokeColor(new Color(mint));
      ctx.setLineWidth(slim?1.3:2);
      ctx.strokePath();
      dots.forEach(([x,y],i)=>{
        const end=i===dots.length-1, r=slim?(end?1.9:.7):(end?3.4:1.7);
        ctx.setFillColor(new Color(end?ink:mint));
        ctx.fillEllipse(new Rect(x-r,y-r,2*r,2*r));
      });
    });
    if(!ok){
      const bars=points.map(v=>has(v)?"▁▂▃▄▅▆▇█"[Math.round(v*7/100)]:"·").join("");
      text(row,slim?bars.slice(-9):bars,slim?8:11,mint);
    }
    if(!slim)box.addSpacer(6);
  }
  function remainingBar(box,item,color){
    if(!wide||!has(item?.left)||!remaining(item).endsWith("%"))return;
    box.addSpacer(3);
    const width=252;
    graphic(box,width,5,"home",fill=>{
      fill(0,0,width,5,"#27394e");
      fill(0,0,Math.round(width*Math.max(0,Math.min(100,item.left))/100),5,item.left<=15?amber:color);
    });
    box.addSpacer(3);
  }
  function quota(box,details){
    for(const [k,name,color] of [["chatgpt","ChatGPT",mint],["gemini","Gemini",pink]]){
      const item=p?.[k];
      pair(box,name+(!mini&&item?.plan?"  "+item.plan:""),remaining(item),color,mini?11:13,"home");
      remainingBar(box,item,color);
      if(details&&item){
        const w=item.windows;
        for(const [period,caption] of [["week","周"],["five","5h"]]){
          const v=w[period];
          pair(box,caption+"  "+(v.stale?"待更新":n(v.left,"%")),v.reset?"重置 "+when(v.reset):"重置未报告",sub,11,"home");
        }
      }
      if(!mini&&(tall||key!=="usage"))box.addSpacer(3);
    }
  }
  function amounts(box,details){
    if(details&&!wide)quota(box,tall);
    if(!mini)pair(box,"Ollama",localState,blue,tall?12:11,"usage");
    if(has(w?.api_usd))pair(box,"OpenAI API",priceApi,ink,tall?12:11,"usage");
    if(has(w?.deepseek_cny))pair(box,"DeepSeek",priceDS,ink,tall?12:11,"usage");
    if(details&&tall&&w){
      box.addSpacer(4);
      if(has(w.today_cny))pair(box,"今日费用",money(w.today_cny,"¥"));
      if(has(w.month_cny))pair(box,"本月费用",money(w.month_cny,"¥"));
      pair(box,"本机文件",when(w.measured));
    }
  }
  function tokenLines(box,full=false){
    if(!a||d?.paused)return;
    const u=a.tokens;
    const stamp=(u?.date||"").slice(5).replace("-","/");
    const start=(u?.weekStart||"").slice(5).replace("-","/");
    const short=v=>{
      if(!has(v))return "—";
      for(const [unit,k] of [["T",1e12],["B",1e9],["M",1e6],["K",1e3]])if(v>=k)return Number((v/k).toFixed(2))+unit;
      return String(v);
    };
    const route=a.reportedModel
      ?(!mini&&a.sampledModel&&a.sampledModel!==a.reportedModel?a.sampledModel+" → ":"")+a.reportedModel
      :"未报告"+(!mini&&a.sampledModel?" · 采样 "+a.sampledModel:"");
    pair(box,mini?"路由":"GPT 实际路由",route,a.reportedModel?mint:sub,mini?10:11,"performance");
    if(!u){pair(box,"Token","未报告",sub,11);return;}
    if(full){
      pair(box,"日 Token  "+stamp,short(u.day),blue);
      pair(box,"周  "+(start?start+"–"+stamp:""),short(u.week),blue);
      pair(box,"累计 · 52 周",short(u.cumulative),pink);
      pair(box,"账号总计",short(u.lifetime),sub);
    }else if(mini){
      pair(box,"日 "+stamp,short(u.day),blue,10);
      pair(box,"周 / 累计",short(u.week)+" / "+short(u.cumulative),blue,10);
    }else{
      const numbers=stamp?"日 "+short(u.day)+" · 周 "+short(u.week)+" · 累计 "+short(u.cumulative):"账号总计 "+short(u.lifetime);
      pair(box,"Token "+stamp,numbers,blue,11,"performance");
    }
  }
  function perf(box){
    if(!a||d?.paused){text(box,d?.paused?"额度已暂停":"等待性能采样",14,amber);return;}
    text(box,n(a.rate," tok/s"),mini?16:tall?24:19,mint,true);
    tokenLines(box,tall);
    if(mini){
      pair(box,"缓存/上下文",n(a.cache,"%")+"/"+n(a.context,"%"),pink,10);
      return;
    }
    pair(box,"缓存 / 上下文",n(a.cache,"%")+" / "+n(a.context,"%"),pink,12);
    pair(box,"已完成",n(a.rounds," 轮"));
    pair(box,"本轮 / 工具",n(a.duration,"s")+" / "+n(a.tools,"s"));
    if(tall){
      box.addSpacer(7);
      pair(box,"上下文用量",n(a.used)+" / "+n(a.limit));
      pair(box,"输出",n(a.output," tok"));
      const rates=(a.recent||[]).filter(has);
      const durations=(a.durations||[]).filter(has);
      pair(box,"近期峰值",rates.length?Math.max(...rates)+" tok/s":"—");
      pair(box,"近期平均用时",durations.length?(durations.reduce((t,v)=>t+v,0)/durations.length).toFixed(1)+"s":"—");
    }
  }
  const mode=!d?"process":key;
  if(!wide&&mode!=="process")weeklyLine(topPlot||meter);
  meter.addSpacer();
  if(!d)text(meter,"额度待更新",11,amber,true);
  if(wide){
    const cols=meter.addStack();
    cols.topAlignContent?.();
    const left=cols.addStack();left.layoutVertically();
    cols.addSpacer(22);
    const right=cols.addStack();right.layoutVertically();
    if(mode==="usage"){
      weeklyLine(left);
      amounts(left,true);tokenLines(left);
      quota(right,true);banked(right);right.addSpacer(7);tasks(right,2,true);
    }
    else if(mode==="performance"){perf(left);weeklyLine(right);tasks(right,3,true);}
    else if(mode==="process"){tasks(left,5,true);quota(right,true);banked(right);right.addSpacer(5);amounts(right,false);}
    else{
      weeklyLine(left);
      tokenLines(left);left.addSpacer(6);
      tasks(left,2,true);
      right.addSpacer(3);pair(right,"Codex",n(a?.rate," tok/s"),mint,13,"performance");
      pair(right,"缓存 / 上下文",n(a?.cache,"%")+" / "+n(a?.context,"%"),blue);right.addSpacer(6);
      quota(right,true);banked(right);right.addSpacer(6);amounts(right,false);
      if(has(w?.today_cny)||has(w?.month_cny))pair(right,"今日 / 月",money(w.today_cny,"¥")+" / "+money(w.month_cny,"¥"));
    }
  }else if(mode==="process"){
    tasks(meter,tall?5:2,!mini);
  }else if(mode==="usage"){
    amounts(meter,true);
    banked(meter);
    if(!mini)tokenLines(meter);
  }else if(mode==="performance"){
    perf(meter);
  }else{
    tasks(meter,tall?2:1,tall);
    meter.addSpacer();
    quota(meter,tall);
    banked(meter);
    if(tall){
      amounts(meter,false);
      if(a){meter.addSpacer(4);pair(meter,"Codex",n(a.rate," tok/s"),blue,11,"performance");}
    }else{
      const amountsShort=[];
      if(has(w?.api_usd))amountsShort.push("API "+priceApi);
      if(has(w?.deepseek_cny)&&(!mini||!amountsShort.length))amountsShort.push("DS "+priceDS);
      text(meter,amountsShort.join("   ·   ")||"Ollama "+localState,11,sub);
    }
  }
  meter.addSpacer();
}
Script.setWidget(meter);
if(advance&&state?.desktop){try{advance();}catch{}}
if(padPreview)await meter.presentExtraLarge();
else if(!config.runsInWidget)await meter.presentMedium();
Script.complete();
