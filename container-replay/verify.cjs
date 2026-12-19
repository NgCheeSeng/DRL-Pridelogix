// Optional headless integration check. No server, downloads, or changes to the study.
const assert = require("node:assert/strict");
const { pathToFileURL } = require("node:url");
const { join } = require("node:path");
const { chromium } = require(process.env.REPLAY_PLAYWRIGHT || "playwright");

async function verify() {
  const browser = await chromium.launch({executablePath:process.env.REPLAY_BROWSER});
  try {
    const page = await browser.newPage({ viewport: {width:1366,height:768} });
    const errors = [];
    page.on("pageerror", err=>errors.push(err.message));
    page.on("request", req=>{if (!req.url().startsWith("file:")) errors.push(req.url());});
    await page.clock.install({time:new Date("2026-01-05T00:00:00Z")});
    await page.clock.pauseAt(new Date("2026-01-05T00:00:01Z"));
    await page.goto(pathToFileURL(join(__dirname,"index.html")).href);
    const click = selector=>page.locator(selector).evaluate(b=>b.click());
    const text = selector=>page.locator(selector).textContent();
    const seek = value=>page.evaluate(v=>{
      const el=document.getElementById("seek");
      el.value=v;
      el.dispatchEvent(new Event("input"));
    },value);
    const pick = i=>page.evaluate(i=>{
      const el=document.getElementById("day");
      el.value=i-1;
      el.dispatchEvent(new Event("change"));
    },i);
    assert.equal(await page.locator("#day option").count(),60);
    assert.equal(await page.locator(".fcfs").count(),1);
    await click("#play");
    await page.clock.runFor(1024);
    assert.equal(await text("#clock"),"08:15");
    await click("#play");
    await page.clock.runFor(1000);
    assert.equal(await text("#clock"),"08:15");
    await seek(69);
    assert.equal(await text("#dueN"),"2");
    await seek(70);
    assert.equal(await text("#dueN"),"1");
    assert.match(await text(".parking"),/C020m/);
    await seek(68);
    assert.doesNotMatch(await text(".parking"),/C02/);
    await click("#nextChoice");
    assert.equal(await text("#clock"),"09:15");
    assert.match(await text(".fcfs .selected"),/C01/);
    await click("#compare");
    assert.equal(await text("#alignment"),"Same inputs · Different choices");
    assert.match(await text(".astar .selected"),/C01/);
    assert.match(await text(".dqn .selected"),/C02/);
    assert.equal(await text(".dqn .station:last-child .cid"),"C01");
    await seek(240);
    assert.match(await text(".dqn .current"),/Resume C01/);
    await click("#report");
    assert.equal(await page.locator(".dayGrid .diff").count(),27);
    await click("[data-day='42']");
    assert.equal(await text("#clock"),"10:45");
    assert.match(await text(".astar .selected"),/C01/);
    assert.match(await text(".dqn .selected"),/C02/);
    await seek(600);
    assert.match(await text(".astar .current"),/2 of 3/);
    assert.match(await text(".dqn .current"),/3 of 3/);
    await click("#single");
    await pick(48);
    assert.equal(await page.locator("#seek").getAttribute("max"),"480");
    await seek(479);
    await click("#play");
    await page.clock.runFor(1200);
    assert.equal(await text("#dayName"),"Day 49 / 60");
    assert.match(await text("#seed"),/11402/);
    await pick(60);
    await seek(479);
    await click("#play");
    await page.clock.runFor(1200);
    assert.equal(await text("#dayName"),"Day 01 / 60");
    assert.equal(await page.locator(".policy").count(),2);
    await pick(60);
    await seek(479);
    await click("#play");
    await page.clock.runFor(1500);
    assert.equal(await text("#clock"),"16:00");
    assert.equal(await page.locator("#play").getAttribute("aria-label"),"Replay day");
    await pick(6);
    await click("#autoplay");
    await seek(479);
    await click("#play");
    await page.clock.runFor(1500);
    assert.equal(await text("#clock"),"16:00");
    assert.equal(await text("#dayName"),"Day 06 / 60");
    console.log("Clock, off-grid arrival, seek, selection, switch, resume, calendar and mode transitions passed.");

    const counts=await page.evaluate(()=>{
      const get=id=>document.getElementById(id);
      let frames=0, closings=0, forks=0;
      const check=(condition,context)=>{ if(!condition) throw Error(context); };
      for(const mode of ["single","compare"]) {
        get(mode).click();
        STUDY.days.forEach((d,i)=>{
          get("day").value=i;
          get("day").dispatchEvent(new Event("change"));
          check(d.close===((i+1)%6===0?960:1080),"closing "+i);
          for(let j=0;j<=d.fcfs.steps.length;j++) {
            const now=480+15*j;
            get("seek").value=j*15;
            get("seek").dispatchEvent(new Event("input"));
            check(+get("inN").textContent===Object.values(d.orders).filter(o=>o.gate<=now).length,"gate "+i);
            if(mode==="compare" && get("alignment").classList.contains("diff")) forks++;
            for(const k of mode==="single"?["fcfs"]:["astar","dqn"]) {
              const card=document.querySelector("."+k);
              const s=d[k].steps[j], msg="day "+(i+1)+" at "+now+" "+k;
              const ends=Object.entries(d[k].ends);
              const done=ends.filter(([,e])=>e.released!=null && e.released<=now).length;
              check(card.querySelector(".done").textContent.trim().startsWith(done+" /"),"done "+msg);
              if(!s) {
                closings++;
                check(card.querySelector(".current").textContent.includes("Shift closed"),msg);
                continue;
              }
              frames++;
              const selected=card.querySelector(".selected");
              check(card.querySelectorAll(".option").length===s.choices.length,"options "+msg);
              check(selected.textContent.includes(s.action),"verb "+msg);
              check((selected.querySelector(".cid")?.textContent||"")===(s.id?"C0"+s.id:""),"target "+msg);
              const inQueue=ends.filter(([id,e])=>d.orders[id].gate<=now&&(e.start==null||e.start>now));
              const paused=ends.filter(([,e])=>e.paused!=null&&e.paused<=now&&(e.resumed==null||e.resumed>now));
              const lanes=card.querySelectorAll(".station");
              [inQueue,paused].forEach((list,l)=>{
                const actual=[...lanes[l].querySelectorAll(".cid")].map(el=>el.textContent).sort();
                check(actual.join()===list.map(([id])=>"C0"+id).sort().join(),"lane "+l+" "+msg);
              });
            }
          }
        });
      }
      return [frames,closings,forks];
    });
    assert.deepEqual(counts,[6960,180,27]);
    await click("#nextChoice");
    for(const width of [320,390,768,1024,1366,1920]) {
      await page.setViewportSize({width,height:820});
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true,"overflow at "+width);
    }
    assert.deepEqual(errors,[]);
    console.log("All 6,960 rendered actions, queues, pause slots, 180 closings, 27 disagreements and six viewport widths passed.");
  } finally {
    await browser.close();
  }
}
verify().catch(err=>{console.error(err); process.exitCode=1;});
