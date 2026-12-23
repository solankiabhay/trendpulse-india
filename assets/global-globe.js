(() => {
  "use strict";
  const canvas = document.querySelector(".gi-globe-canvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d", { alpha: true });
  if (!ctx) return;
  const globe = canvas.closest(".gi-globe");
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const points = {
    americas: [[70,-168],[62,-145],[58,-130],[52,-125],[48,-124],[42,-123],[36,-121],[32,-117],[27,-112],[23,-108],[20,-103],[18,-97],[15,-92],[10,-84],[8,-78],[9,-75],[13,-77],[18,-76],[22,-80],[26,-80],[29,-82],[31,-81],[34,-77],[38,-74],[42,-70],[46,-64],[50,-58],[54,-60],[58,-67],[62,-72],[66,-78],[70,-90],[72,-110],[70,-130],[70,-168]],
    southAmerica: [[12,-81],[8,-78],[4,-77],[-2,-80],[-7,-78],[-12,-77],[-18,-70],[-23,-70],[-29,-71],[-36,-73],[-43,-73],[-51,-74],[-55,-68],[-53,-63],[-48,-66],[-42,-64],[-35,-58],[-28,- fifty],[-22,-48],[-16,-40],[-9,-35],[-4,- https],[2,-50],[6,-60],[9,-70],[12,-81]],
    eurasia: [[72,-10],[70,25],[68,45],[65,60],[70,85],[68,105],[62,125],[58,140],[52,145],[48,135],[43,130],[40,122],[35,120],[30,122],[25,120],[22,115],[18,110],[12,108],[8,105],[5,100],[1,103],[-5,110],[-8,115],[-7,125],[-4,135],[0,140],[5,145],[10,140],[15,135],[20,125],[24,115],[28,110],[32,105],[35,95],[40,85],[42,75],[38,65],[35,55],[30,50],[25,45],[20,40],[15,42],[12,48],[8,45],[5,40],[10,35],[15,30],[20,25],[25,20],[30,15],[35,10],[40,5],[45,0],[50,-5],[55,-10],[60,-8],[65,-12],[72,-10]],
    africa: [[35,-17],[32,-5],[30,10],[25,25],[18,35],[10,42],[2,45],[-8,42],[-15,40],[-22,35],[-30,30],[-35,20],[-34,15],[-28,12],[-20,10],[-10,12],[0,8],[8,5],[15,-5],[20,-15],[28,-17],[35,-17]],
    india: [[25,68],[23,72],[20,73],[17,74],[14,77],[10,79],[8,77],[10,74],[14,72],[18,69],[22,68],[25,68]],
    australia: [[-11,113],[-17,116],[-22,114],[-27,114],[-34,116],[-35,122],[-33,130],[-32,137],[-26,142],[-19,147],[-15,145],[-12,136],[-11,128],[-11,113]]
  };
  // Correct intentionally coarse outline coordinates; no external map or runtime dependency.
  points.southAmerica = [[12,-81],[8,-78],[4,-77],[-2,-80],[-7,-78],[-12,-77],[-18,-70],[-23,-70],[-29,-71],[-36,-73],[-43,-73],[-51,-74],[-55,-68],[-53,-63],[-48,-66],[-42,-64],[-35,-58],[-28,-52],[-22,-48],[-16,-40],[-9,-35],[-4,-38],[2,-50],[6,-60],[9,-70],[12,-81]];
  let angle = 0, raf = 0, visible = true, last = 0;
  const resize = () => {
    const dpr = Math.min(window.devicePixelRatio || 1, 1.6);
    const size = Math.max(240, Math.round(canvas.clientWidth * dpr));
    if (canvas.width !== size || canvas.height !== size) { canvas.width = size; canvas.height = size; }
  };
  const draw = (time) => {
    if (!visible) { raf = 0; return; }
    resize();
    const w=canvas.width,h=canvas.height,cx=w/2,cy=h/2,r=w*.475;
    ctx.clearRect(0,0,w,h);
    const glow=ctx.createRadialGradient(cx*.82,cy*.72,r*.08,cx,cy,r*1.2);
    glow.addColorStop(0,"rgba(37,126,190,.28)"); glow.addColorStop(.72,"rgba(7,39,68,.88)"); glow.addColorStop(1,"rgba(2,13,26,.98)");
    ctx.save(); ctx.beginPath(); ctx.arc(cx,cy,r,0,Math.PI*2); ctx.clip();
    ctx.fillStyle=glow; ctx.fillRect(0,0,w,h);
    const project=(lat,lon)=>{
      const p=lat*Math.PI/180, l=(lon+angle)*Math.PI/180;
      const x=Math.cos(p)*Math.sin(l), y=-Math.sin(p), z=Math.cos(p)*Math.cos(l);
      return z>-.015 ? {x:cx+x*r,y:cy+y*r,z} : null;
    };
    ctx.strokeStyle="rgba(104,190,246,.24)"; ctx.lineWidth=Math.max(1,w/700);
    for(let lat=-60;lat<=60;lat+=30){
      ctx.beginPath(); let started=false;
      for(let lon=-180;lon<=180;lon+=3){const q=project(lat,lon); if(q){if(!started){ctx.moveTo(q.x,q.y);started=true;}else ctx.lineTo(q.x,q.y);}else started=false;}
      ctx.stroke();
    }
    for(let lon=-180;lon<180;lon+=30){
      ctx.beginPath(); let started=false;
      for(let lat=-89;lat<=89;lat+=2){const q=project(lat,lon);if(q){if(!started){ctx.moveTo(q.x,q.y);started=true;}else ctx.lineTo(q.x,q.y);}else started=false;}
      ctx.stroke();
    }
    Object.values(points).forEach(poly=>{
      ctx.beginPath(); let started=false;
      poly.forEach(([lat,lon])=>{const q=project(lat,lon);if(q){if(!started){ctx.moveTo(q.x,q.y);started=true;}else ctx.lineTo(q.x,q.y);}else started=false;});
      ctx.closePath(); ctx.fillStyle="rgba(75,164,205,.58)";ctx.fill();
      ctx.strokeStyle="rgba(144,218,244,.72)";ctx.lineWidth=Math.max(1.1,w/560);ctx.stroke();
    });
    const india=project(22,79), dubai=project(25,55), usa=project(39,-98);
    [[india,"#f2ce83"],[dubai,"#73d6ff"],[usa,"#83b9ff"]].forEach(([p,color])=>{
      if(!p)return;ctx.beginPath();ctx.arc(p.x,p.y,Math.max(3,w*.008),0,Math.PI*2);ctx.fillStyle=color;ctx.shadowColor=color;ctx.shadowBlur=w*.035;ctx.fill();ctx.shadowBlur=0;
    });
    ctx.restore();
    const rim=ctx.createRadialGradient(cx,cy,r*.86,cx,cy,r*1.04);
    rim.addColorStop(0,"rgba(93,184,242,0)");rim.addColorStop(.82,"rgba(88,181,244,.10)");rim.addColorStop(1,"rgba(132,210,255,.75)");
    ctx.beginPath();ctx.arc(cx,cy,r,0,Math.PI*2);ctx.strokeStyle=rim;ctx.lineWidth=Math.max(2,w*.012);ctx.stroke();
    if(!reduceMotion.matches){const dt=last?Math.min(40,time-last):16;angle=(angle+dt*.006)%360;last=time;raf=requestAnimationFrame(draw);}
  };
  const start=()=>{if(!raf&&!reduceMotion.matches){last=0;raf=requestAnimationFrame(draw);}else if(!raf)draw(0);};
  const stop=()=>{if(raf){cancelAnimationFrame(raf);raf=0;}};
  const observer=new IntersectionObserver(entries=>{visible=entries[0].isIntersecting;if(visible)start();else stop();},{threshold:.05});
  observer.observe(globe);
  reduceMotion.addEventListener?.("change",()=>{stop();start();});
  window.addEventListener("resize",()=>{resize();if(!raf)draw(0);},{passive:true});
  start();
})();