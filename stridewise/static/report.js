// Draw the Plotly charts using the theme colours from the CSS, and redraw them when the theme changes.
(function(){
 const root=document.documentElement;
 function css(v){return getComputedStyle(root).getPropertyValue(v).trim();}
 // charts.py writes a few neutral greys for the dark theme; swap them for the current theme's colours.
 const NEUTRAL={'#c3c2b7':'--text-2','#8a8984':'--muted','#1a1a19':'--surface'};
 function recolour(x,map){
  if(typeof x==='string') return map[x.toLowerCase()]||x;
  if(Array.isArray(x)) return x.map(v=>recolour(v,map));
  if(x&&typeof x==='object'){const o={};for(const k in x) o[k]=recolour(x[k],map);return o;}
  return x;
 }
 function layout(l){
  const t=(o,k,v)=>{o[k]=Object.assign({},o[k]||{},v);};
  const out=Object.assign({},l);
  t(out,'font',{color:css('--text-2')});
  out.title=Object.assign({},out.title||{});t(out.title,'font',{color:css('--text')});
  t(out,'hoverlabel',{bgcolor:css('--surface'),bordercolor:css('--border'),font:{color:css('--text')}});
  t(out,'legend',{font:Object.assign({},(out.legend||{}).font,{color:css('--text-2')})});
  for(const k of Object.keys(out)){
   if(!/^[xy]axis\d*$/.test(k)) continue;
   const a=Object.assign({},out[k],{gridcolor:css('--grid'),linecolor:css('--border')});
   if(a.rangeselector) a.rangeselector=Object.assign({},a.rangeselector,{bgcolor:css('--surface-2'),
     activecolor:css('--border'),font:Object.assign({},a.rangeselector.font,{color:css('--text-2')})});
   out[k]=a;
  }
  return out;
 }
 const cfg={displayModeBar:false,responsive:true};
 function draw(){
  const map={};for(const [hex,v] of Object.entries(NEUTRAL)) map[hex]=css(v);
  for(const [id,f] of Object.entries(window.FIGS||{})){
   const el=document.getElementById(id);
   if(el) Plotly.react(el,recolour(f.data,map),layout(recolour(f.layout,map)),cfg);
  }
 }
 draw();
 document.addEventListener('themechange',draw);
})();
