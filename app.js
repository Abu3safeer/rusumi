(function(){
"use strict";
var RY=108e5,DAY=864e5,$=function(i){return document.getElementById(i)};
var S={idx:null,days:{},pend:{},shown:[],q:"",pl:"",kind:"",fresh:"",sig:"",route:null};
function h(t,a){var e=document.createElement(t);if(a)for(var k in a){k==="class"?e.className=a[k]:k==="text"?e.textContent=a[k]:e.setAttribute(k,a[k])}
 for(var i=2;i<arguments.length;i++){var c=arguments[i];if(c!=null)e.appendChild(typeof c==="string"?document.createTextNode(c):c)}return e}
function p2(n){return n<10?"0"+n:""+n}
function dkey(t){var d=new Date(t+RY);return d.getUTCFullYear()+"-"+p2(d.getUTCMonth()+1)+"-"+p2(d.getUTCDate())}
function clock(t){var d=new Date(t+RY),H=d.getUTCHours();return{hm:p2(H)+":"+p2(d.getUTCMinutes()),ap:H<12?"ص":"م"}}
var fd=new Intl.DateTimeFormat("ar-u-ca-gregory-nu-latn",{weekday:"long",day:"numeric",month:"long",year:"numeric",timeZone:"UTC"});
function dlabel(k,nk){var diff=Math.round((Date.parse(k)-Date.parse(nk))/DAY);return{rel:diff===0?"اليوم":diff===-1?"أمس":diff===1?"غدًا":"",txt:fd.format(new Date(k+"T00:00:00Z"))}}
function stamp(iso){var t=Date.parse(iso);if(isNaN(t))return iso;var c=clock(t);return fd.format(new Date(dkey(t)+"T00:00:00Z"))+" — "+c.hm+" "+c.ap+" (الرياض)"}
function cd(ms){var s=Math.max(0,Math.floor(ms/1e3));return p2(Math.floor(s/3600))+":"+p2(Math.floor(s%3600/60))+":"+p2(s%60)}
var KIND={tv:"📡 تلفاز",web:"🌐 ويب",movie:"🎬 فيلم",ova:"💿 OVA",special:"✨ خاص",other:"•"};
function kg(e){return e.medium==="tv"?"tv":e.medium==="web"?"web":"other"}
function today(){return dkey(Date.now())}

/* ---------- data (lazy, cached in memory) ---------- */
function getJSON(u){return fetch(u,{cache:"default"}).then(function(r){if(!r.ok)throw new Error(r.status);return r.json()})}
function loadIndex(){return getJSON("data/index.json?v="+Math.floor(Date.now()/6e4))}
function dayInfo(d){for(var i=0;i<S.idx.days.length;i++)if(S.idx.days[i].d===d)return S.idx.days[i]}
function loadDay(d){
 if(S.days[d])return Promise.resolve(S.days[d]);
 var inf=dayInfo(d);if(!inf)return Promise.resolve([]);
 if(S.pend[d])return S.pend[d];
 return S.pend[d]=getJSON("data/days/"+d+".json?v="+encodeURIComponent(inf.u)).then(function(j){
  S.days[d]=(j.episodes||[]).map(prep);delete S.pend[d];return S.days[d]
 }).catch(function(){delete S.pend[d];S.days[d]=[];return[]});
}
function prep(e){
 e.t=Date.parse(e.air_time_utc);e.platforms=(e.platforms||[]).map(function(p){return typeof p==="string"?{name:p,url:""}:p});
 var s=e.story=e.story||{};s.before=s.before||[];s.after=s.after||[];s.side=s.side||[];e.is_new=e.is_new!==false;
 e.hay=[e.title,e.title_en,e.title_ar].concat(e.platforms.map(function(p){return p.name})).join(" ").toLowerCase();return e}
function allLoaded(){var a=[];for(var k in S.days)a=a.concat(S.days[k]);return a}

/* ---------- ui pieces ---------- */
function match(e){
 if(S.pl&&e.platforms.every(function(p){return p.name!==S.pl}))return false;
 if(S.kind&&kg(e)!==S.kind)return false;
 if(S.fresh==="new"&&!e.is_new)return false;if(S.fresh==="rerun"&&e.is_new)return false;
 return !S.q||e.hay.indexOf(S.q)>=0}
function status(el,t,now){var d=t-now;
 if(d<=0){el.className="b st aired";el.textContent="✅ صدرت";return}
 el.className="b st up";el.textContent="";
 if(d<DAY){el.appendChild(document.createTextNode("⏳ بعد "));el.appendChild(h("span",{class:"cd",text:cd(d)}))}else el.textContent="🕒 قادمة"}
var DBN={anidb:"AniDB",tvdb:"TVDB",tmdb:"TMDB"};
function dbLine(e){
 var d=e.dbs||{},ks=Object.keys(d).filter(function(k){return DBN[k]});
 if(!ks.length&&!e.numbering_note)return null;
 var w=h("div",{class:"links dbs"});
 ks.forEach(function(k){var x=d[k],t=DBN[k];
  if(x.season!=null||x.episode!=null)t+=" "+(x.season!=null?"م"+x.season+" ":"")+(x.episode!=null?"ح"+x.episode:"");
  w.appendChild(x.url?h("a",{href:x.url,target:"_blank",rel:"noopener noreferrer",text:t+" ↗"}):h("span",{text:t}))});
 if(e.numbering_note)w.appendChild(h("span",{class:"nn",title:"ملاحظة الترقيم",text:"ℹ️ "+e.numbering_note}));
 return w}

function card(e,now){
 var aired=e.t<=now,c=clock(e.t),title=e.title_ar||e.title_en||e.title,alt=[];
 if(e.title_en&&e.title_en!==title)alt.push(e.title_en);if(e.title&&e.title!==title&&e.title!==e.title_en)alt.push(e.title);
 var m=h("div",{class:"meta"});
 m.appendChild(h("span",{class:"b ep",text:"الحلقة "+e.episode+(e.episode_total?" / "+e.episode_total:"")}));
 if(e.season)m.appendChild(h("span",{class:"b",text:"الموسم: "+e.season}));
 m.appendChild(h("span",{class:"b "+(e.is_new?"new":"rerun"),text:e.is_new?"🆕 جديدة":"🔁 إعادة"}));
 m.appendChild(h("span",{class:"b",text:KIND[e.medium]||KIND.other}));
 var st=h("span",{class:"b st"});st.dataset.t=e.t;st.dataset.role="s";status(st,e.t,now);m.appendChild(st);
 if(e.verification_level>=2)m.appendChild(h("span",{class:"b",title:"تم التحقق من مصدرين أو أكثر",text:"✔ موثّقة"}));
 var L=h("div",{class:"links"});
 e.platforms.forEach(function(p){L.appendChild(p.url?h("a",{href:p.url,target:"_blank",rel:"noopener noreferrer",text:p.name+" ↗"}):h("span",{text:p.name}))});
 var tt=e.anilist_id?h("a",{href:"#/anime/"+e.anilist_id,text:title}):title;
 var b=h("div",null,h("p",{class:"title"},tt),alt.length?h("p",{class:"alt",text:alt.join(" · ")}):null,m,L);
 var s=e.story;if(s.before.length||s.after.length||s.side.length){var ul=h("ul");
  if(s.before.length)ul.appendChild(h("li",{text:"قبلها: "+s.before.join(" ← ")}));
  if(s.after.length)ul.appendChild(h("li",{text:"بعدها: "+s.after.join(" → ")}));
  s.side.forEach(function(x){ul.appendChild(h("li",{text:"ملحق: "+x}))});
  b.appendChild(h("details",null,h("summary",{text:"📖 موقعها في القصة"}),ul))}
  var dl=dbLine(e);if(dl)b.appendChild(dl)
 return h("article",{class:"card"},h("div",{class:"time"},h("b",{text:c.hm}),h("span",{text:c.ap+" · الرياض"})),b)}
function group(root,eps,now,nk){
 var cur=null,box;eps.sort(function(a,b){return b.t-a.t});
 eps.forEach(function(e){var k=dkey(e.t);
  if(k!==cur){cur=k;var l=dlabel(k,nk);root.appendChild(h("h3",{class:"day"},h("a",{href:"#/day/"+k,class:"brand",text:l.rel||l.txt}),l.rel?h("small",{text:l.txt}):null));box=h("div",{class:"cards"});root.appendChild(box)}
  box.appendChild(card(e,now))})}

/* ---------- views ---------- */
function signature(){var n=0,now=Date.now();allLoaded().forEach(function(e){if(e.t<=now)n++});return n+"|"+today()}
function render(){
 var r=S.route,now=Date.now(),nk=today(),root=$("view");root.textContent="";S.sig=signature();
 var older=$("older");older.hidden=true;older.disabled=false;
 if(r.v==="anime"){return renderAnime(r.id,root,now,nk)}
 var dayList=r.v==="day"?[r.d]:S.shown,eps=[];
 dayList.forEach(function(d){eps=eps.concat((S.days[d]||[]).filter(match))});
 var up=[];
 if(r.v==="home"){up=eps.filter(function(e){return e.t>now&&dkey(e.t)===nk}).sort(function(a,b){return a.t-b.t});
  eps=eps.filter(function(e){return up.indexOf(e)<0})}
 if(r.v==="day"){var l=dlabel(r.d,nk);root.appendChild(h("div",{class:"hero"},h("h2",{text:(l.rel?l.rel+" — ":"")+l.txt}),h("p",{class:"note",text:dayInfo(r.d)?"عدد الحلقات في هذا اليوم: "+dayInfo(r.d).n:"لا توجد بيانات محفوظة لهذا اليوم."})));
  var days=S.idx.days,i=-1;days.forEach(function(x,j){if(x.d===r.d)i=j});
  var nav=h("div",{class:"nav"});var prev=nearest(r.d,-1),next=nearest(r.d,1);
  nav.appendChild(prev?h("a",{href:"#/day/"+prev,text:"→ اليوم السابق"}):h("span"));nav.appendChild(next?h("a",{href:"#/day/"+next,text:"اليوم التالي ←"}):h("span"));root.appendChild(nav)}
 if(up.length){var sec=h("section",{class:"today"},h("h2",{text:"⏳ قادمة اليوم"}),h("div",{class:"cards"}));up.forEach(function(e){sec.lastChild.appendChild(card(e,now))});root.appendChild(sec)}
 group(root,eps,now,nk);
 $("empty").hidden=!!(eps.length||up.length);
 var tot=0;dayList.forEach(function(d){tot+=(S.days[d]||[]).length});
 $("count").textContent=(eps.length+up.length)+" حلقة معروضة من "+tot+" محمّلة"+(r.v==="home"?" ("+S.shown.length+" يوم)":"");
 if(r.v==="home"){var o=olderDay();older.hidden=!o}
 $("date").value=r.v==="day"?r.d:"";
}
function nearest(d,dir){var ds=S.idx.days.map(function(x){return x.d}).sort();var best=null;
 ds.forEach(function(x){if(dir<0&&x<d)best=x;if(dir>0&&x>d&&!best)best=x});return best}
function olderDay(){var ds=S.idx.days.map(function(x){return x.d}).filter(function(d){return d<S.shown[S.shown.length-1]}).sort().reverse();return ds[0]||null}
function renderAnime(id,root,now,nk){
 var eps=allLoaded().filter(function(e){return String(e.anilist_id)===String(id)}).sort(function(a,b){return b.t-a.t});
 var older=$("older");older.hidden=!olderDay2();$("count").textContent="";$("empty").hidden=true;
 if(!eps.length){root.appendChild(h("div",{class:"hero"},h("h2",{text:"جارٍ البحث عن العمل…"}),h("p",{class:"note",text:"لم يظهر في الأيام المحمّلة بعد. يمكنك تحميل أيام أقدم."})));return}
 var e=eps[0],title=e.title_ar||e.title_en||e.title,hero=h("div",{class:"hero"},h("h2",{text:title}),h("p",{class:"alt",text:[e.title_en,e.title].filter(Boolean).join(" · ")}));
 var s=e.story;
 if(s.before.length||s.after.length||s.side.length){var ul=h("ul");
  if(s.before.length)ul.appendChild(h("li",{text:"قبله: "+s.before.join(" ← ")}));
  if(s.after.length)ul.appendChild(h("li",{text:"بعده: "+s.after.join(" → ")}));
  s.side.forEach(function(x){ul.appendChild(h("li",{text:"ملحق: "+x}))});
  hero.appendChild(h("details",{open:""},h("summary",{text:"📖 موقعه في القصة"}),ul))}
 else hero.appendChild(h("p",{class:"note",text:"لا توجد معلومات تسلسل قصصي لهذا العمل حاليًا."}));
 hero.appendChild(h("p",{class:"note",text:"حلقات هذا العمل في الأيام المحمّلة: "+eps.length}));root.appendChild(hero);
 group(root,eps.slice(),now,nk)}
function olderDay2(){var ds=Object.keys(S.days).sort();var oldest=ds[0];return S.idx.days.map(function(x){return x.d}).filter(function(d){return !S.days[d]}).sort().reverse().filter(function(d){return !oldest||d<oldest})[0]||null}

function route(){
 var m=location.hash.replace(/^#\/?/,"").split("/"),r;
 if(m[0]==="day"&&/^\d{4}-\d{2}-\d{2}$/.test(m[1]||""))r={v:"day",d:m[1]};
 else if(m[0]==="anime"&&m[1])r={v:"anime",id:decodeURIComponent(m[1])};else r={v:"home"};
 S.route=r;window.scrollTo(0,0);
 var need;
 if(r.v==="day")need=loadDay(r.d);
 else if(r.v==="anime")need=animeFind(r.id);
 else{var nk=today(),ds=S.idx.days.map(function(x){return x.d}).sort().reverse(),c=ds.filter(function(d){return d<=nk}),
   pick=c.filter(function(d){return d===nk||d===dkey(Date.now()-DAY)});if(!pick.length)pick=c.slice(0,2);
   S.shown=pick.slice().sort().reverse();need=Promise.all(pick.map(loadDay))}
 need.then(function(){if(S.route===r)render()});
}
function animeFind(id){ // load days newest-first (max 7) until the title is seen
 var ds=S.idx.days.map(function(x){return x.d}).sort().reverse().filter(function(d){return d<=today()}),i=0;
 function step(){if(i>=ds.length||i>=7)return Promise.resolve();
  var seen=allLoaded().some(function(e){return String(e.anilist_id)===String(id)});if(seen)return Promise.resolve();
  return loadDay(ds[i++]).then(step)}
 return step()}
function loadOlder(){
 var b=$("older");b.disabled=true;var r=S.route;
 if(r.v==="anime"){var d=olderDay2();if(!d)return;loadDay(d).then(render);return}
 var d1=olderDay();if(!d1)return;
 var rest=S.idx.days.map(function(x){return x.d}).filter(function(d){return d<S.shown[S.shown.length-1]}).sort().reverse().slice(0,2);
 Promise.all(rest.map(loadDay)).then(function(){S.shown=S.shown.concat(rest);render()})}

function tick(){var now=Date.now();if(signature()!==S.sig){render();return}
 var els=document.querySelectorAll('[data-role="s"]');for(var i=0;i<els.length;i++)status(els[i],+els[i].dataset.t,now)}

function init(idx){
 S.idx=idx;S.idx.days.sort(function(a,b){return a.d<b.d?1:-1});
 var names={};
 $("updated").textContent="آخر تحديث للبيانات: "+stamp(idx.updated)+" · "+idx.days.length+" يوم محفوظ";
 var nk=today(),f=idx.days.filter(function(x){return x.d>nk}).map(function(x){return x.d}).sort().slice(0,7),fu=$("future");
 f.forEach(function(d){var l=dlabel(d,nk);fu.appendChild(h("a",{href:"#/day/"+d,text:(l.rel?l.rel+" · ":"")+l.txt.split(" ").slice(0,3).join(" ")}))});fu.hidden=!f.length;
 var ds=idx.days.map(function(x){return x.d}).sort();$("date").min=ds[0];$("date").max=ds[ds.length-1];
 window.addEventListener("hashchange",route);route();setInterval(tick,1e3);
 // platform filter fills as days load
 var sel=$("platform"),have={};
 var fill=function(){var c={};allLoaded().forEach(function(e){e.platforms.forEach(function(p){c[p.name]=(c[p.name]||0)+1})});
  Object.keys(c).sort(function(a,b){return c[b]-c[a]||a.localeCompare(b)}).forEach(function(n){if(!have[n]){have[n]=1;sel.appendChild(h("option",{value:n,text:n}))}})};
 setInterval(fill,1500);
}
$("q").addEventListener("input",function(){S.q=this.value.trim().toLowerCase();if(S.idx)render()});
["platform","kind","fresh"].forEach(function(id){var k=id==="platform"?"pl":id;$(id).addEventListener("change",function(){S[k]=this.value;if(S.idx)render()})});
$("date").addEventListener("change",function(){if(this.value)location.hash="#/day/"+this.value});
$("older").addEventListener("click",loadOlder);
loadIndex().then(init).catch(function(){$("updated").textContent="تعذّر تحميل البيانات. حدّث الصفحة بعد قليل."});
})();
