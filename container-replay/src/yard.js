// Original vector artwork. Movement follows the replay clock and bay changes.
const Yard = (() => {
  const colors = ["", "#2463b4", "#c54e26", "#087c71", "#8153b3"];
  const repeat = (n, fn) => Array.from({length:n}, (_,i) => fn(i)).join("");
  const wheels = (...xs) => xs.map(x => `<g transform="translate(${x},0)">
    <circle r="15" fill="#162d42"/><circle r="10.5" fill="#546878"/><circle r="8" fill="#ccd7dc"/>
    <circle r="4.5" fill="#486073"/><circle r="2" fill="#d5e1e5"/></g>`).join("");
  function cargo(x, y, c) {
    return `<g transform="translate(${x},${y})">
      <rect width="94" height="33" rx="1" fill="${c}"/>
      <path d="M0 0h94v3H0z" fill="#fff" opacity=".24"/>
      ${repeat(15,i=>`<path d="M${4+i*6} 5v25" stroke="#173953" opacity=".21" stroke-width="2"/>`)}
      <path d="M69 7h20v7H69z" fill="#fff" opacity=".7"/>
    </g>`;
  }
  function background(u) {
    const tree = (x,y,s) => `<g transform="translate(${x},${y}) scale(${s})">
      <path d="M0 0v-59" stroke="#47695e" stroke-width="7"/>
      <path d="M-22-44Q-13-101 1-101T24-43Q24-23 0-24T-22-44" fill="#65a989"/>
      <path d="M1-100Q18-94 24-43Q24-24 0-24Z" fill="#33857b"/>
      <path d="M0-24v-44M0-42l-12-13M0-49l10-9" stroke="#376e68" stroke-width="3" fill="none"/>
    </g>`;
    return `<defs>
      <linearGradient id="sky${u}" x1="0" y1="0" x2="0" y2="1">
        <stop stop-color="#b8e1f4"/><stop offset="1" stop-color="#f2f9ef"/>
      </linearGradient>
      <linearGradient id="road${u}" x1="0" y1="0" x2="0" y2="1">
        <stop stop-color="#9eb1bc"/><stop offset="1" stop-color="#bbcbd2"/>
      </linearGradient>
      <linearGradient id="door${u}" x1="0" y1="0" x2="0" y2="1">
        <stop stop-color="#152b40"/><stop offset="1" stop-color="#365269"/>
      </linearGradient>
      <pattern id="warn${u}" width="14" height="14" patternUnits="userSpaceOnUse" patternTransform="rotate(35)">
        <rect width="14" height="14" fill="#233d52"/><rect width="7" height="14" fill="#ffc453"/>
      </pattern>
      <pattern id="wall${u}" width="10" height="7" patternUnits="userSpaceOnUse">
        <rect width="10" height="7" fill="#e7eff1"/><rect width="2" height="7" fill="#d4e1e6"/>
      </pattern>
    </defs>
    <rect width="920" height="176" fill="url(#sky${u})"/>
    <circle cx="435" cy="53" r="28" fill="#fff0b9"/>
    <g fill="white" opacity=".83">
      <path d="M10 42a13 13 0 0 1 14-10h9a21 21 0 0 1 40 0h7a11 11 0 0 1 12 10z"/>
      <path d="M241 64a12 12 0 0 1 13-11h9a17 17 0 0 1 31 0q25-5 30 11zM476 29q1-7 15-7q22-31 46-2q16-2 20 9z"/>
    </g>
    <path d="M0 119Q43 105 67 110T153 90Q185 82 225 97T312 97T419 102T560 85L680 131V157H0" fill="#b3d5d8"/>
    <g fill="#98bdc9"><path d="M0 154v-40h143v-8h45V83h19v31h49v-8h35v14h21V88h43v14h27v8h26V94h70v18h122v54H0"/>
      <path d="M198 88V73m136 15V62m9 26V70" stroke="#96bdca" stroke-width="4"/>
      ${repeat(5,i=>`<path d="M${315+8*i} 94v4" stroke="#d6edee" stroke-width="4"/>`)}
    </g>
    <path d="M0 142Q14 123 42 131T87 127T187 127T259 131T354 127T448 125T526 129T605 125V162H0" fill="#77ae98"/>
    ${tree(106,160,.87)}${tree(138,158,.6)}${tree(523,160,.71)}${tree(545,159,.93)}
    ${cargo(226,90,"#d38b46")}${cargo(226,124,"#45868c")}${cargo(321,124,"#c96847")}${cargo(416,124,"#5889ae")}
    <path d="M0 152H920v21H0" fill="#baced3"/>
    <path d="M0 154H596M0 165H584" stroke="#748e9e" stroke-width="3"/>
    ${repeat(14,i=>`<path d="M${22+i*43} 149v19" stroke="#738c9a" stroke-width="4"/>`)}
    <path d="M0 170H920v94H0" fill="url(#road${u})"/>
    <path d="M565 170H920v30l-208 5-35-9-116-9-43-2ZM0 173h121l50 16H0" fill="#546f80" opacity=".32"/>
    <path d="M0 235h516" stroke="#eff3ec" opacity=".95" stroke-width="4" stroke-dasharray="41 26"/>
    <path d="M192 200h58l-5-10 31 13-49 14 14-10h-64z" fill="#e8f0ef"/>
    <path d="M323 189h309M281 245h400l136-41h103" stroke="#fff5c1" stroke-width="4" fill="none"/>
    <path d="M778 193l-7 4h149v-4zm-45 51 7-5h180v5z" fill="#e3e9e7"/>
    <g stroke="#607988" stroke-width="5" fill="none">
      <path d="M182 168V44q0-10 13-10h22M498 165V70q0-8-13-8h-17"/>
      <path d="M202 35h24m233 28h21" stroke="#385467" stroke-width="7" stroke-linecap="round"/>
    </g>
    <path d="M602 17H920V174H602z" fill="url(#wall${u})"/>
    <path d="M602 17l-48 30v121l48 6" fill="#afc4cd"/>
    ${repeat(6,i=>`<path d="M${559+i*7} ${48-i*4}v${117+i*5}" stroke="#a1b9c4" stroke-width="2"/>`)}
    <path d="M550 47l51-34h319v10H601l-51 33z" fill="#314c60"/>
    <path d="M553 52l48-32h319" stroke="#018477" stroke-width="5" fill="none"/>
    <path d="M602 28h318v6H602" fill="#bdcfd7"/>
    <path d="M554 144l48 2h318v29H602l-48-6" fill="#879fac"/>
    <path d="M612 64h191v112H612" fill="#6a8394"/>
    <path d="M621 71h173v107H621" fill="url(#door${u})"/>
    <path d="M624 75h168m-168 5h168m-168 5h168" stroke="#50687b" stroke-width="3"/>
    <path d="M620 95v80h-8V95zm174 0h9v80h-9z" fill="url(#warn${u})"/>
    <path d="M605 64h205v6H605" fill="#273f54"/>
    <rect x="669" y="36" width="75" height="25" fill="#20465a" rx="3"/>
    <text x="707" y="54" fill="white" text-anchor="middle" font-weight="700" font-size="15" letter-spacing="1.3">BAY 01</text>
    <path d="M819 60h101v27H819z" fill="#45667a"/>
    <path d="M822 64h98v18h-98z" fill="#80adb9"/>
    <path d="M849 62v23m34-23v23m32-23v23" stroke="#e4edf0" stroke-width="4"/>
    <rect x="826" y="107" width="42" height="67" fill="#718e9c"/>
    <path d="M830 111h34v22h-34z" fill="#b5dfe7"/><path d="M833 141h9" stroke="#e3eff3" stroke-width="3"/>
    ${repeat(3,i=>`<g transform="translate(${875+(i%2)*24} ${149-26*Math.floor(i/2)})"><rect width="23" height="24" fill="#b37c48"/><rect x="2" y="1" width="21" height="21" fill="#dead74"/><path d="M12 0v9" stroke="#fae4af" stroke-width="5"/></g>`)}
    <g fill="#ffba3f" stroke="#355263" stroke-width="3">
      <rect x="599" y="148" width="8" height="33" rx="3"/><rect x="807" y="148" width="8" height="33" rx="3"/>
    </g>
    <g>
      <path d="M0 89h85v88H0" fill="#f6faf5"/><path d="M85 89l20 7v76l-20 5" fill="#bad1d5"/>
      <path d="M0 89h89l21 7v9l-21-6H0M0 165h85v12H0" fill="#2a586a"/>
      <path d="M0 88h88l22 7" stroke="#0f8d7e" stroke-width="6"/>
      <path d="M8 106h67v29H8z" fill="#4e7889"/><path d="M11 109h61v22H11z" fill="#90c3cf"/>
      <path d="M20 131l20-22h8l-19 22m25 0 18-20v8l-10 12" fill="#bde9e9"/>
      <path d="M42 107v26" stroke="#37566a" stroke-width="3"/>
      <text x="42" y="156" font-weight="800" text-anchor="middle" font-size="14" letter-spacing="2" fill="#375369">GATE</text>
      <path class="arm" d="M124 159l20-79" stroke="#f9fcfc" stroke-width="7"/>
      <path class="arm" d="M124 159l20-79" stroke="#e36c48" stroke-dasharray="10 9" stroke-width="7"/>
      <rect x="113" y="148" width="19" height="31" rx="2" fill="#eb9532"/><rect x="116" y="151" width="13" height="10" fill="#355266"/>
      <circle cx="122" cy="156" r="3" fill="#79ecbe"/>
    </g>
    ${[65,105,844,890].map((x,i)=>`<g transform="translate(${x},${i<2?205:228})"><ellipse cx="5" cy="3" rx="18" ry="3" fill="#485c6a" opacity=".28"/><rect x="-12" width="24" height="4" rx="1" fill="#3b5362"/><path d="M-9 0l7-23h4L9 0" fill="#e87136"/><path d="M-5-11h10l1 5H-6" fill="#f6f5e5"/></g>`).join("")}
    <rect class="sunset" width="920" height="264" fill="#ffae69" opacity="0"/>`;
  }
  function tractor() {
    return `<g class="tractor" visibility="hidden">
      <ellipse cx="486" cy="218" rx="191" ry="8" fill="#243d51" opacity=".25"/>
      <path d="M316 180h342v17H316" fill="#263b4f"/><rect x="408" y="194" width="38" height="15" rx="4" fill="#526c7b"/>
      <path d="M314 193v-34l21-31 37-3 12 11v50h-43l-8 9z" fill="#f9fcfa"/>
      <path d="M349 128q5-19 32-22v29z" fill="#e6eef0"/>
      <path d="M318 159l19-27h14l-11 27zm27 0 10-27h15v27z" fill="#214158"/>
      <path d="M323 155l15-21h9l-8 15zm27-2 7-19h11v6z" fill="#4b788f"/>
      <path d="M345 163h29v20h-32" stroke="#c7d7dd" fill="none" stroke-width="2"/>
      <path d="M315 176h17m-17 5h14m33-14h8m-27-16v14" stroke="#365264" stroke-width="3"/>
      <path d="M312 190h22v11h-22z" fill="#577585"/><path d="M314 187h10" stroke="#ffc34a" stroke-width="5"/>
      <rect x="391" y="105" width="267" height="80" rx="3" fill="currentColor"/>
      ${repeat(25,i=>`<path d="M${401+i*10.4} 111v67" stroke="#142539" opacity=".23" stroke-width="4"/><path d="M${404+i*10.4} 111v67" stroke="white" opacity=".15" stroke-width="2"/>`)}
      <path d="M391 181h267v6H391z" fill="#172b40" opacity=".42"/>
      <path d="M392 107h265" stroke="white" stroke-width="3" opacity=".44"/>
      <text class="stencil" x="524" y="159" font-size="40" letter-spacing="2" fill="white" font-weight="800" text-anchor="middle"></text>
      <path d="M628 115h19v9h-19zM400 161h17v11h-17z" fill="#f2eee3"/>
      <path d="M394 189h262" stroke="#f5f1ec" stroke-width="4" stroke-dasharray="17 15"/>
      <g transform="translate(0,203)">${wheels(355,392,561,594,627)}</g>
    </g>`;
  }
  function forklift() {
    return `<g class="lift">
      <ellipse cx="722" cy="207" rx="61" ry="5" fill="#1c3d57" opacity=".21"/>
      <g class="forks"><path d="M660 194h39v-4h-39" fill="#223448"/>
        <g class="parcel"><path d="M663 165h31v25h-31z" fill="#d99a59"/>
        <path d="M675 165h6v9h-6z" fill="#f5dbac"/><path d="M664 185h30" stroke="#88643e" stroke-width="2"/></g>
      </g>
      <path d="M695 142v54h8v-54z" fill="#21374a"/>
      <path d="M710 181v-34h27l10 34" stroke="#283f50" stroke-width="5" fill="none"/>
      <path d="M705 146h38" stroke="#ffbd42" stroke-width="6" stroke-linecap="round"/>
      <path d="M705 182h29v-7h20q9 0 9 8v14h-58" fill="#ee9326"/>
      <path d="M705 182h28v-7h22l6 3v8h-56" fill="#ffca54"/>
      <path d="M735 160v14h-14" stroke="#23394a" stroke-width="5" fill="none"/>
      <g transform="translate(0,198)"><circle cx="716" r="11" fill="#1b3042"/><circle cx="716" r="5" fill="#b4c4cb"/>
      <circle cx="750" r="10" fill="#1b3042"/><circle cx="750" r="4" fill="#b4c4cb"/></g>
    </g>`;
  }
  function mount(el, key) {
    el.innerHTML = `<svg viewBox="0 0 920 264" aria-hidden="true">${background(key)}${tractor()}${forklift()}</svg>`;
    const find = s => el.querySelector("."+s);
    const truck = find("tractor"), lift = find("lift"), parcel = find("parcel"), forks = find("forks");
    const sunset = find("sunset");
    let active = null, leaving = null;
    return (id, phase, now, animate, motion) => {
      if (active !== id) {
        leaving?.remove();
        leaving = null;
        if (active && animate && motion) {
          const old = truck.cloneNode(true);
          leaving = old;
          truck.before(old);
          const anim = old.animate([{transform:"translateX(0px)"},{transform:"translateX(-680px)"}],
            {duration:195, easing:"cubic-bezier(.62,0,.82,.34)"});
          anim.onfinish = () => old.remove();
        }
        active = id;
        truck.getAnimations().forEach(a=>a.cancel());
        truck.setAttribute("visibility", id ? "visible" : "hidden");
        if (id) {
          truck.style.color = colors[id];
          truck.querySelector("text").textContent = "C0" + id;
          if (animate && motion) truck.animate([{transform:"translateX(-680px)"},{transform:"translateX(0px)"}],
            {duration:285, delay:leaving ? 190 : 0,
             easing:"cubic-bezier(.23,.7,.32,1)",fill:"backwards"});
        }
      }
      const loading = phase === "unloading";
      const wave = loading && motion ? (1-Math.cos(now*Math.PI/15))/2 : 0;
      lift.setAttribute("transform", `translate(${wave*29} 0)`);
      forks.setAttribute("transform", `translate(0 ${-wave*17})`);
      parcel.setAttribute("visibility",loading && wave<.94 ? "visible":"hidden");
      sunset.setAttribute("opacity",Math.max(0,(now-840)/1300));
    };
  }
  return {mount,colors};
})();
