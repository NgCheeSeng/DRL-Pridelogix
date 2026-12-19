"use strict";
// The player reads archived actions. Policy inference is confined to the exporter.
(() => {
const {days} = window.STUDY;
const $ = id => document.getElementById(id);
const pad = n => String(n).padStart(2,"0");
const time = n => pad(Math.floor(n/60)) + ":" + pad(Math.floor(n%60));
const open = 480;
const names = {fcfs:"FCFS", astar:"Bounded A*", dqn:"DQN"};
const phases = {setup:"Setup", unloading:"Unloading", closeout:"Closeout", buffer:"Buffer", idle:"Idle"};
const short = id => "C" + pad(id);
const title = (a,id) => id ? a + (a==="Switch" ? " to " : " ") + short(id) : a;
const formatDate = (day,long=false) => new Date(day.date+"T00:00:00Z").toLocaleDateString("en-GB",
  {weekday:long?"long":"short",day:"numeric",month:"short",year:long?"numeric":undefined,timeZone:"UTC"});
const sum = values => values.reduce((a,b)=>a+b,0);
const ids = d => Object.keys(d.orders).map(Number);
const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
const icons = {
  chart:"M4 20V11h3v9zM11 20V4h3v16zM18 20v-6h3v6z",
  single:"M4 6h16M4 12h16M4 18h16",
  split:"M3 4h7v16H3zM14 4h7v16h-7z",
  clock:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2",
  left:"m15 6-6 6 6 6",right:"m9 6 6 6-6 6",down:"m6 9 6 6 6-6",
  back:"M5 5v14M19 5l-10 7 10 7Z",forward:"M19 5v14M5 5l10 7-10 7Z",
  play:"M6 4v16l14-8z",pause:"M6 4h4v16H6zM15 4h4v16h-4z",
  fork:"M5 20v-3a5 5 0 0 1 5-5h4a5 5 0 0 0 5-5V3M5 17V3M2 6l3-3 3 3M16 6l3-3 3 3",
  truck:"M3 17H2V5h13v12H8M15 9h4l3 5v3h-1M14 17h2M8 17.5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0m13 0a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
  arrival:"M3 12h12m-5-5 5 5-5 5M15 4h5v16h-5",
  list:"M8 6h13M8 12h13M8 18h13M3 6h.5M3 12h.5M3 18h.5",
  close:"M5 5l14 14M19 5 5 19",check:"m4 12 5 5L20 6",
  box:"m3 7 9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10M7 5l9 5",
  holding:"M8 7v10m8-10v10", queue:"M2 7h5v10H2zM10 7h5v10h-5zM18 7h4v10h-4z",
  restart:"M3 4v6h6M3 10a9 9 0 1 1 1 7"
};
function icon(key) {
  return `<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="${["play","pause"].includes(key)?"currentColor":"none"}" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[key]}"/></svg>`;
}
document.querySelectorAll("[data-i]").forEach(e=>e.outerHTML=icon(e.dataset.i));
const decisions = days.flatMap((d,i)=>d.fcfs.steps.flatMap((s,j)=>s.choices.length>1?[[i,j]]:[]));
const forks = days.flatMap((d,i)=>d.forks.map(j=>[i,j]));
let compare=false, dayIndex=0, minute=open, running=false, frameId=0;
let currentTick=-1, lastMinute=-1, players={}, lastClock=0, endAt=0;
const gateTime = id => day().orders[id].gate;
const day=()=>days[dayIndex];
const keys=()=>compare?["astar","dqn"]:["fcfs"];
const tick=()=>Math.floor((minute-open)/15);
const p100=t=>100*(t-open)/(day().close-open);
const label=(id)=>`<b class="cid" style="--c:${Yard.colors[id]}" title="${day().orders[id].id}">${short(id)}</b>`;
const inPast = t => t!=null && t<=minute;
function state(k,id) {
  const order=day().orders[id], e=day()[k].ends[id];
  if(inPast(e.released)) return "Done";
  if(minute>=day().close) return "Unfinished";
  if(!inPast(order.gate)) return "En route";
  if(!inPast(e.start)) return "Waiting";
  if(inPast(e.paused)&&!inPast(e.resumed)) return "Paused";
  return phases[day()[k].steps[tick()].phase];
}
function queueOrder(a,b) {
  const x=day().orders[a], y=day().orders[b];
  return x.gate-y.gate || x.released-y.released || x.id.localeCompare(y.id);
}
function renderOrders() {
  const d=day();
  const todo=ids(d).filter(i=>!inPast(d.orders[i].gate))
    .sort((a,b)=>Number(inPast(d.orders[b].released))-Number(inPast(d.orders[a].released))
      || d.orders[a].eta-d.orders[b].eta || a-b);
  const arrived=ids(d).filter(i=>inPast(d.orders[i].gate)).sort(queueOrder);
  function orderRow(id) {
    const o=d.orders[id], here=inPast(o.gate);
    const size=o.size==="high-cube"?"40 ft HC":o.size+" ft";
    const shown=inPast(o.released);
    const desc=shown ? `${size} · ${o.cargo}` : "Awaiting disclosure";
    const note = here ? `Gate ${time(o.gate)}` : shown ? `ETA ${time(o.eta)}` : "Unannounced";
    let status = "";
    if(here) {
      status=keys().map(k=>{
        const s=state(k,id), end=d[k].ends[id];
        const prefix=compare?(k==="astar"?"A* ":"DQN "):"";
        let tail="";
        if(s==="Waiting") tail=" "+Math.floor(minute-o.gate)+"m";
        if(s==="Paused") tail=" "+Math.floor(minute-end.paused)+"m";
        if(s==="Done") tail=" "+time(end.released);
        return `<span class="st-${s}">${prefix}${s.toLowerCase()}${tail}</span>`;
      }).join(" · ");
    } else if (shown && o.eta<minute) status="Past ETA";
    return `<article class="order ${!shown?"undisclosed":""}">
        <div>${label(id)}<strong>${note}</strong>${o.urgent&&shown?'<span class="urgent">Urgent</span>':""}</div>
        <p>${desc}</p>${status?`<div class="orderStatus">${status}</div>`:""}</article>`;
  }
  $("dueN").textContent=todo.length;
  $("inN").textContent=arrived.length;
  $("due").innerHTML=todo.map(orderRow).join("")||'<p class="empty">All orders have arrived.</p>';
  $("arrived").innerHTML=arrived.map(orderRow).join("")||'<p class="empty">No arrivals yet.</p>';
  $("manifestNote").textContent = todo.some(id=>!inPast(d.orders[id].released))
    ? "Only the viewer sees unannounced orders. Each policy sees bookings once disclosed."
    : "Gate times are actual arrivals. The dispatcher acts every 15 minutes.";
}
function createBoard(k) {
  const card = document.createElement("section");
  card.className="policy card "+k;
  const method = {fcfs:"First come, first served",astar:"Forecast search",dqn:"Deep Q-learning"}[k];
  card.innerHTML=`<div class="policyHead">
    <h2><b class="accent"></b>${names[k]}<small>${method}</small></h2><span class="done"></span></div>
    <div class="scene"><div class="yard"></div><div class="phase"></div></div>
    <div class="parking"></div><div class="explain"></div>`;
  $("boards").append(card);
  const find=selector=>card.querySelector("."+selector);
  const paint=Yard.mount(find("yard"),k);
  return {paint, count:find("done"), info:find("explain"), parking:find("parking"), phase:find("phase")};
}
function explain(k, s) {
  const row=day()[k], stats=row.ends;
  if(!s) {
    const missed=ids(day()).filter(i=>!stats[i].released);
    const text=missed.map(i=>short(i)+(stats[i].paused!==null?" (paused)":" (unstarted)")).join(", ");
    return `<div class="current"><span>Shift closed</span><strong>${row.completed} of ${ids(day()).length} completed</strong></div>
      <p>${missed.length?"Unfinished orders include "+text+".":"Every order cleared the bay before or at closing."}</p>
      <div class="summary">${row.pauses.length} interruptions · ${sum(row.pauses)} min paused · ${row.cost} cost · ${row.reward.toFixed(5)} reward</div>`;
  }
  const target=s.id, a=s.action;
  const start=open+15*tick();
  const one=s.choices.length===1;
  let reason="";
  if(a==="Wait") {
    reason=Object.keys(s.public).length ?
      "No waiting or paused order can clear the bay by closing under the P90 rule." :
      ids(day()).every(i=>state(k,i)==="Done")?"All containers are finished. The bay stays free.":
      "No container was ready at this decision. Check again at "+time(start+15)+".";
  } else if(one) {
    reason={Start:"This is the only waiting order that fits before closing.",
      Resume:"The paused order is the only feasible choice. Its progress is preserved.",
      Continue:{buffer:"The 30-minute buffer must finish before the bay is free.",
        closeout:"Unloading is complete. Finish the 15-minute closeout.",
        unloading:"No legal interruption is available. Keep unloading."}[s.phase]}[a];
  } else if(k==="fcfs") {
    reason=a==="Continue"?"FCFS keeps the current container even when a switch is allowed.":
      "Pick the earliest eligible gate arrival. Booking time and ID break ties.";
  } else if(k==="astar") {
    reason=`Lowest forecast loss bound after ${s.expanded} ${s.expanded===1?"expansion":"expansions"}. Search order breaks ties.`;
  } else {
    reason="Highest learned Q-value among the legal actions. Higher means a better predicted return.";
  }
  const newPause=a==="Switch"?ids(day()).find(i=>stats[i].paused===start):null;
  const heading=a==="Switch"?`Pause ${short(newPause)} · Start ${short(target)}`:title(a,target);
  const choices=[...s.choices].sort((a,b)=>{
    if(a.verb==="Continue"||b.verb==="Resume") return -1;
    if(b.verb==="Continue"||a.verb==="Resume") return 1;
    return queueOrder(a.id,b.id);
  }).map(c=>{
    const chosen=c.verb===a && c.id===target;
    const pri=c.id!==null?s.public[c.id]:null;
    const gate=k==="fcfs"&&c.id ? `Gate ${time(gateTime(c.id))}`:"";
    const context=c.verb==="Resume"?`${start-stats[c.id].paused}m paused`:
      c.verb==="Continue"?"in bay":c.id?`${start-gateTime(c.id)}m wait`:"";
    const value=c.value===undefined?gate:k==="astar"?`Bound ${c.value.toFixed(6)}`:`Q ${c.value.toFixed(5)}`;
    return `<div class="option ${chosen?"selected":""}">
      <span class="check">${chosen?icon("check"):""}</span>
      <strong>${c.verb==="Switch"?"Switch to":c.verb}</strong>${c.id?label(c.id):""}
      ${pri?`<span class="points">${pri[0]} pts · ${context}</span>`:""}
      <span class="value">${value}</span>${chosen?'<span class="sr">Chosen</span>':""}</div>`;
  }).join("");
  let forecast="";
  if(target) {
    const [,median,release]=s.public[target];
    forecast=`<div class="forecast">${s.phase==="buffer"?"Closeout finished":"P50 finish"} ${time(median)} <span>·</span> P90 bay release ${time(release)}</div>`;
  }
  return `<div class="current"><span>${time(start)} – ${time(start+15)}</span><strong>${heading}</strong></div>
    <p>${reason}</p>
    <div class="optionList" aria-label="Legal actions">${choices}</div>${forecast}`;
}
function updateBoard(k, stepChange, minuteChange, animate) {
  const b=players[k], d=day(), row=d[k], s=row.steps[tick()];
  const id=s?.id??null, status=s?phases[s.phase]:"Closed";
  b.paint(id,s?.phase,minute,animate,!motion.matches);
  if (stepChange) {
    b.info.innerHTML=explain(k,s);
    const completed=ids(d).filter(i=>state(k,i)==="Done").length;
    b.count.innerHTML=`${icon("check")} ${completed} / ${ids(d).length} done`;
  }
  if (minuteChange) {
    const e=row.ends[id], worked=e?sum(e.segments.map(([l,r])=>Math.min(r-l,Math.max(0,Math.floor(minute)-l)))):0;
    b.phase.innerHTML=`<span class="signal ${id?"busy":""}"></span>${status}${id?" · "+short(id):""}${s?.phase==="unloading"?" · "+worked+" min":""}`;
    if(!stepChange && b.chips && !ids(d).some(i=>(gateTime(i)<=lastMinute)!==inPast(gateTime(i)))) {
      b.parking.querySelectorAll("[data-since]").forEach(el=>{
        el.textContent=Math.floor(minute-el.dataset.since)+"m";
      });
      return;
    }
    const nextChips = new Set();
    function lane (stateName,title,ic) {
      const members=ids(d).filter(i=>state(k,i)===stateName).sort(queueOrder);
      const chips=members.map(i=>{
        const t=stateName==="Paused"?row.ends[i].paused:d.orders[i].gate;
        const key=stateName+i;
        nextChips.add(key);
        const entering=b.chips&&!b.chips.has(key)&&Math.floor(minute)===t;
        return `<span class="chip${entering?" entering":""}">${label(i)}<span data-since="${t}">${Math.floor(minute-t)}m</span></span>`;
      }).join("");
      return `<div class="station"><span class="stationTitle">${icon(ic)}${title}</span>${chips||'<span class="empty">Empty</span>'}</div>`;
    }
    b.parking.innerHTML=minute===d.close ? `<div class="station">${icon("clock")}Closed at ${time(minute)} · ${row.urgent} urgent completed</div>` :
      lane("Waiting","Queue","queue")+lane("Paused","Paused","holding");
    b.chips=nextChips;
  }
}

function setupTimeline() {
  const d=day(), len=d.close-open;
  const marks = compare?d.forks:d.fcfs.steps.flatMap((s,i)=>s.choices.length>1?[i]:[]);
  $("markers").innerHTML=marks.map(i=>`<i style="left:${i*1500/len}%"></i>`).join("");
  $("hours").innerHTML=Array.from({length:len/120+1},(_,i)=>`<span>${time(open+i*120)}</span>`).join("");
  $("seek").max=len;
  $("lanes").innerHTML=keys().map(k=>{
    const events=d[k].steps;
    const blocks=events.map((s,i)=>{
      const bg=s.id ? Yard.colors[s.id]:"#dbe3e8";
      const tooltip=`${time(open+15*i)} · ${title(s.action,s.id)} · ${phases[s.phase]}`;
      return `<button class="block ${s.phase} ${s.id&&s.phase!=="unloading"?"stripe":""}" style="--c:${bg}"
        data-t="${i}" title="${tooltip}" aria-label="${names[k]} ${tooltip}">${s.phase==="setup"||s.action==="Resume"?s.id:""}</button>`;
    }).join("");
    return `<div class="lane"><strong>${names[k]}</strong><div class="blocks">${blocks}<i class="cursor"></i></div></div>`;
  }).join("");
  $("totals").innerHTML=keys().map(k=>{
    const r=d[k];
    return `<div><b>${names[k]} at close</b> ${r.completed}/${ids(d).length} done · ${r.pauses.length} ${r.pauses.length===1?"switch":"switches"} · ${sum(r.pauses)} min paused · ${r.cost} cost</div>`;
  }).join("");
  $("nActions").textContent=d.fcfs.steps.length+" intervals";
  if($("log").open) makeLog();
}
function makeLog() {
  const d=day();
  const rows=d.fcfs.steps.map((_,i)=>{
    const cells=keys().map(k=>{
      const s=d[k].steps[i], c=s.costs, start=open+15*i;
      const waiting=ids(d).filter(id=>{
        const e=d[k].ends[id];
        return gateTime(id)<=start && (e.start===null||e.start>=start);
      }).sort(queueOrder).map(short);
      return `<td><b>${title(s.action,s.id)}</b> · ${phases[s.phase]}
        <div>Queue before selection · ${waiting.join(" → ")||"Empty"}</div>
        <div>${s.choices.length===1?"Only legal action":s.choices.map(c=>title(c.verb,c.id)).join(" / ")}</div>
        <div>Wait ${c[0]} · Pause ${c[1]} · Switch ${c[2]} · Unfinished split ${c[3]}</div>
        <div>Cost ${sum(c)} · Reward ${s.reward.toFixed(6)}</div></td>`;
    }).join("");
    return `<tr data-t="${i}"><td><button data-t="${i}" class="link">${time(open+i*15)}</button>
      ${compare&&d.forks.includes(i)?'<b class="fork">Split decision</b>':""}</td>${cells}</tr>`;
  }).join("");
  $("logBody").innerHTML=`<table><thead><tr><th>Time</th>${keys().map(k=>`<th>${names[k]}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table>`;
  trackRow();
}
function trackRow() {
  if(!$("log").open) return;
  document.querySelectorAll("#logBody tr[data-t]").forEach(r=>r.classList.toggle("active",+r.dataset.t===tick()));
}
function summaryReport() {
  const total=sum(days.map(d=>ids(d).length));
  const urgent=sum(days.map(d=>ids(d).filter(i=>d.orders[i].urgent).length));
  const rows=Object.keys(names).map(k=>{
    const n=prop=>sum(days.map(d=>d[k][prop]));
    const waits=days.flatMap(d=>d[k].waits);
    const full=days.filter(d=>d[k].completed===ids(d).length).length;
    const splits=sum(days.map(d=>d[k].pauses.length));
    return `<tr><th>${names[k]}</th><td>${n("completed")}/${total}</td><td>${full}</td><td>${n("urgent")}/${urgent}</td>
      <td>${(sum(waits)/waits.length).toFixed(1)}m</td><td>${splits}</td><td>${n("cost").toLocaleString("en-GB")}</td></tr>`;
  }).join("");
  const columns=Array.from({length:10},(_,i)=>`<span class="weekNum" style="grid-column:${i+2}">W${pad(i+1)}</span>`).join("");
  const rowsOfWeek=["Mon","Tue","Wed","Thu","Fri","Sat"].map((name,i)=>
    `<span class="weekday" style="--r:${i+2}">${name}</span>`).join("");
  const grid=days.map((d,i)=>`<button data-day="${i}" class="${d.forks.length?"diff":""}" style="--w:${2+Math.floor(i/6)};--r:${2+i%6}"
    aria-label="Day ${i+1}, ${formatDate(d)}${d.forks.length?", compare first different decision":", open at 08:00"}"
    title="Week ${Math.floor(i/6)+1} · ${formatDate(d)} · Seed ${d.seed}">${pad(i+1)}</button>`).join("");
  $("reportBody").innerHTML=`<p>All three policies saw the same ${total} synthetic inbound containers. Mean wait runs from gate arrival to first unloading for started orders.</p>
    <div class="scroll"><table><thead><tr><th>Policy</th><th>Done</th><th>Full days</th><th>Urgent</th><th>Mean wait</th><th>Switches</th><th>Cost</th></tr></thead>
    <tbody>${rows}</tbody></table></div>
    <h3>Where decisions differ</h3>
    <p>On the ${forks.length} highlighted days, Bounded A* and DQN chose differently with identical inputs. Select a highlighted day to compare that decision. Other days open at 08:00.</p>
    <div class="dayGrid">${columns}${rowsOfWeek}${grid}</div>
    <p><b>Day 01 at 09:15</b> shows an interruption. <b>Day 43 at 10:45</b> shows a queue choice on the only day the two policies finished different numbers of orders.</p>
    <p class="fine">The first 48 days use held-out seed 11401. The next 12 restart the simulation calendar with seed 11402. These are separate scenarios. Results cover this selection only. Each A* decision uses up to ${STUDY.budget} expansions. DQN uses checkpoint seed ${STUDY.dqn.optimizer_seed}.</p>`;
}
function paint(live=false) {
  const d=day(), t=tick(), m=Math.floor(minute);
  const stepChange=currentTick!==t, minuteChange=lastMinute!==m;
  const animate=live && stepChange && t===currentTick+1;
  if(minuteChange) {
    $("clock").textContent=time(m);
    $("seek").value=m-open;
    $("seek").setAttribute("aria-valuetext",time(m));
    renderOrders();
  }
  if(stepChange) {
    const fork=d.forks.includes(t);
    const ended=minute===d.close;
    $("alignment").hidden=!compare;
    $("alignment").textContent=ended?"Shift closed":fork?"Same inputs · Different choices":
      d.same[t]?"Same inputs · Same choice":"Different states";
    $("alignment").classList.toggle("diff",fork&&!ended);
    $("back").disabled=minute===open;
    $("forward").disabled=ended;
    trackRow();
    if(!running||fork||ended) {
      $("announce").textContent=time(m)+" "+keys().map(k=>{
        const s=d[k].steps[t];
        return names[k]+" "+(s?title(s.action,s.id):"Closed");
      }).join(", ");
    }
    updatePlay();
  }
  for(const k of keys()) updateBoard(k,stepChange,minuteChange,animate);
  const percent=p100(minute)+"%";
  $("elapsed").style.width=percent;
  $("lanes").style.setProperty("--at",percent);
  lastMinute=m; currentTick=t;
}
function load(i,at=open) {
  dayIndex=i;
  minute=Math.min(day().close,Math.max(open,at));
  endAt=0;
  currentTick=lastMinute=-1;
  const d=day();
  $("single").setAttribute("aria-pressed",!compare);
  $("compare").setAttribute("aria-pressed",compare);
  $("nextChoice").querySelector("span").textContent=compare?"Next difference":"Next choice";
  $("nextChoice").title=compare?"Jump to the next disagreement with identical policy inputs":"Jump to the next interval with multiple legal actions";
  $("dayName").textContent="Day "+pad(i+1)+" / 60";
  $("day").value=i;
  $("date").textContent=formatDate(d,true);
  $("seed").textContent="Week "+pad(Math.floor(i/6)+1)+" · Seed "+d.seed;
  $("prevDay").disabled=i===0;
  $("nextDay").disabled=i===days.length-1;
  $("boards").classList.toggle("compare",compare);
  $("boards").replaceChildren();
  players=Object.fromEntries(keys().map(k=>[k,createBoard(k)]));
  setupTimeline();
  paint();
}
function updatePlay() {
  const ended=minute===day().close;
  const name=running?"Pause":ended?"Replay day":"Play";
  if($("play").getAttribute("aria-label")===name) return;
  $("play").setAttribute("aria-label",name);
  $("play").title=name+" (Space)";
  $("play").innerHTML=icon(running?"pause":ended?"restart":"play");
}
function stop() {
  if(running) document.querySelectorAll(".tractor").forEach(t=>t.getAnimations().forEach(a=>a.finish()));
  cancelAnimationFrame(frameId);
  running=false; endAt=0;
  updatePlay();
}
function playback(now) {
  if(!running) return;
  if(minute<day().close) {
    minute=Math.min(day().close,minute+Math.max(0,now-lastClock)*15/1000);
    paint(true);
    if(minute===day().close) {
      endAt=now;
      if(!$("autoplay").checked || (compare && dayIndex===59)) return stop();
    }
  } else if(!$("autoplay").checked) return stop();
  else if(now-endAt>=1000) {
    if(dayIndex===59) { compare=true; load(0); }
    else load(dayIndex+1);
  }
  lastClock=now;
  frameId=requestAnimationFrame(playback);
}
function toggle() {
  if(running) return stop();
  if(minute===day().close) jump(open);
  running=true;
  updatePlay();
  lastClock=performance.now();
  frameId=requestAnimationFrame(playback);
}
function jump(at) {
  stop();
  minute=Math.max(open,Math.min(day().close,at));
  paint();
}
function step(dir) {
  const at=(minute-open)/15;
  jump(open+15*(dir>0?Math.floor(at)+1:Math.ceil(at)-1));
}
function changeMode(value) {
  if(value!==compare) {stop(); compare=value; load(dayIndex,minute);}
}
function pick(i) {
  stop();
  load(i);
}
function nextChoice() {
  stop();
  const list=compare?forks:decisions;
  const [i,j]=list.find(([i,j])=>i>dayIndex || (i===dayIndex&&j>tick())) || list[0];
  load(i,open+j*15);
}
for(let w=0;w<10;w++) {
  const group=document.createElement("optgroup");
  group.label="Week "+pad(w+1)+" · Seed "+days[w*6].seed;
  days.slice(w*6,w*6+6).forEach((d,j)=>{
    const i=w*6+j;
    group.append(new Option(`Day ${pad(i+1)} · ${formatDate(d)} · ${ids(d).length} orders`,i));
  });
  $("day").append(group);
}
$("day").onchange=e=>pick(+e.target.value);
$("prevDay").onclick=()=>pick(dayIndex-1);
$("nextDay").onclick=()=>pick(dayIndex+1);
$("single").onclick=()=>changeMode(false);
$("compare").onclick=()=>changeMode(true);
$("nextChoice").onclick=nextChoice;
$("play").onclick=toggle;
$("back").onclick=()=>step(-1);
$("forward").onclick=()=>step(1);
$("seek").oninput=e=>jump(open+ +e.target.value);
$("log").ontoggle=()=>{if($("log").open) makeLog();};
$("lanes").onclick=$("logBody").onclick=e=>{
  const node=e.target.closest("[data-t]");
  if(node) {
    jump(open+15*Number(node.dataset.t));
    document.querySelector(".transport").scrollIntoView({block:"nearest"});
  }
};
$("report").onclick=()=>{stop(); $("results").showModal();};
$("close").onclick=()=>$("results").close();
$("reportBody").onclick=e=>{
  const button=e.target.closest("[data-day]");
  if(!button) return;
  $("results").close();
  const i=+button.dataset.day;
  if(days[i].forks.length) compare=true;
  load(i,open+15*(days[i].forks[0]||0));
};
document.addEventListener("visibilitychange",()=>{if(document.hidden)stop();});
document.addEventListener("keydown",e=>{
  if($("results").open||e.altKey||e.metaKey||e.ctrlKey||/^(INPUT|SELECT|SUMMARY)$/.test(e.target.tagName)) return;
  if(e.code==="Space" && (e.target.tagName!=="BUTTON"||e.target.id==="play")) {
    e.preventDefault();
    if(!e.repeat) toggle();
  } else if(e.key==="ArrowLeft"||e.key==="ArrowRight") {
    e.preventDefault(); step(e.key==="ArrowRight"?1:-1);
  }
});
summaryReport();
load(0);
})();
