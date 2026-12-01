// Nav bar: the light/dark toggle, the Refresh button, and the background-job status line.
(function(){
  const root=document.documentElement;

  // Theme: saved choice, else the system setting (base.html applies it before the page paints).
  const tbtn=document.getElementById('theme');
  function label(){if(tbtn) tbtn.textContent=root.dataset.theme==='light'?'☾':'☀';}
  label();
  if(tbtn) tbtn.addEventListener('click',()=>{
    root.dataset.theme=root.dataset.theme==='light'?'dark':'light';
    try{localStorage.setItem('theme',root.dataset.theme);}catch(e){}
    label();
    document.dispatchEvent(new Event('themechange'));
  });

  // A report opened straight from disk has no server for the links and Refresh to talk to.
  const btn=document.getElementById('refresh'), msg=document.getElementById('jobmsg');
  if(location.protocol==='file:'){document.querySelectorAll('nav.nav a, #refresh').forEach(e=>e.remove()); return;}
  if(!btn) return;  // the static demo site
  let was=null;
  function describe(s){
    const p=s.progress;
    if(!p) return s.running==='sync'?'Downloading from Garmin…':'Rebuilding…';
    let t=(p.step?`Step ${p.step} of ${p.steps} · `:'')+p.label;
    if(p.total) t+=` · ${p.done.toLocaleString()} of ${p.total.toLocaleString()} (${Math.floor(100*p.done/p.total)}%)`;
    else if(p.done) t+=` · ${p.done.toLocaleString()} so far`;
    return t+'…';
  }
  function show(s){
    btn.disabled=!!s.running;
    if(s.running){msg.className='jobmsg';msg.textContent=describe(s);}
    else if(s.last_error){msg.className='jobmsg err';msg.textContent=s.last_error;}
    else{msg.textContent='';}
    if(was && !s.running && !s.last_error){location.reload();}
    was=s.running;
  }
  function poll(){fetch('/api/status').then(r=>r.json()).then(s=>{show(s);if(s.running)setTimeout(poll,3000);});}
  btn.addEventListener('click',()=>{fetch('/api/refresh',{method:'POST'}).then(r=>r.json()).then(s=>{show(s);setTimeout(poll,1500);});});
  poll();
})();
