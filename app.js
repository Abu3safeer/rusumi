/* رسومي — lightweight front end (vanilla JS, no build). Data: data/index.json, data/days/YYYY-MM-DD.json, data/series/*.json */
(function(){"use strict";
const RY=108e5,DAY=864e5,HR=36e5,RM=matchMedia("(prefers-reduced-motion: reduce)").matches;
const $=id=>document.getElementById(id);
const S={have:new Set(),idx:null,days:{},pend:{},sl:null,slp:null,files:{},q:"",fav:false,ecc:new Set(),eccp:null,r:null,tok:0};
const h=(t,a,...k)=>{const e=document.createElement(t);for(const n in a||{}){const v=a[n];if(v==null||v===false)continue;n==="class"?e.className=v:n==="text"?e.textContent=v:e.setAttribute(n,v===true?"":v)}
 k.flat().forEach(c=>{if(c!=null&&c!==false)e.append(c)});return e};
const p2=n=>n<10?"0"+n:""+n;
const store=(k,v)=>{try{if(v===undefined)return JSON.parse(localStorage.getItem("rusumi:"+k));localStorage.setItem("rusumi:"+k,JSON.stringify(v))}catch(e){return null}};
const norm=s=>String(s==null?"":s).toLowerCase().normalize("NFD").replace(/[\u0300-\u036f\u064B-\u065F\u0670\u0640]/g,"").replace(/[أإآٱ]/g,"ا").replace(/ى/g,"ي").replace(/ة/g,"ه").replace(/ؤ/g,"و").replace(/ئ/g,"ي").replace(/[^a-z0-9\u0600-\u06FF]+/g," ").trim();
const safe=u=>typeof u==="string"&&/^https?:\/\//i.test(u)?u:"";
const nz=v=>v!=null&&v!=="";
const json=u=>fetch(u).then(r=>{if(!r.ok)throw new Error(r.status);return r.json()});
const minute=()=>Math.floor(Date.now()/6e4);

/* ---------- time zones ---------- */
const TZR="Asia/Riyadh",OFF={},DT={};
const validZone=z=>{try{new Intl.DateTimeFormat("en",{timeZone:z});return true}catch(e){return false}};
let TZB=TZR;try{TZB=Intl.DateTimeFormat().resolvedOptions().timeZone||TZR}catch(e){}
const TS=Object.assign({mode:"riyadh",ask:false},store("tz")||{});
let TZ=TZR;
function offMin(z,t){t=Math.floor((t==null?Date.now():t)/6e4)*6e4;const k=z+"|"+t;if(OFF[k]!=null)return OFF[k];
 const f=DT[z]||(DT[z]=new Intl.DateTimeFormat("en-US",{timeZone:z,hourCycle:"h23",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit"})),o={};
 f.formatToParts(new Date(t)).forEach(x=>o[x.type]=x.value);return OFF[k]=Math.round((Date.UTC(+o.year,o.month-1,+o.day,+o.hour%24,+o.minute,+o.second)-t)/6e4)}
const shifted=t=>t+offMin(TZ,t)*6e4;
function key(d){return d.getUTCFullYear()+"-"+p2(d.getUTCMonth()+1)+"-"+p2(d.getUTCDate())}
const dkey=t=>key(new Date(shifted(t)));            // local calendar day of instant t
const rkey=t=>key(new Date(t+RY));                  // Riyadh day (data files are keyed by it)
const today=()=>dkey(Date.now());
const addDays=(k,n)=>key(new Date(Date.parse(k+"T00:00:00Z")+n*DAY));
const wallToUtc=(k,z)=>{const g=Date.parse(k+"T00:00:00Z");return g-offMin(z,g-offMin(z,g)*6e4)*6e4};
function rFiles(k){const a=rkey(wallToUtc(k,TZ)),b=rkey(wallToUtc(addDays(k,1),TZ)-1);return a===b?[a]:[a,b]}
function clock(t){const d=new Date(shifted(t)),H=d.getUTCHours();return{hm:(H%12||12)+":"+p2(d.getUTCMinutes()),ap:H<12?"ص":"م"}}
const fmt=o=>new Intl.DateTimeFormat("ar-u-ca-gregory-nu-latn",Object.assign({timeZone:"UTC"},o));
const FL=fmt({weekday:"long",day:"numeric",month:"long"}),FW=fmt({weekday:"short"}),FM=fmt({day:"numeric",month:"short"});
const D0=k=>new Date(k+"T00:00:00Z");
function stamp(iso){const t=Date.parse(iso);if(isNaN(t))return"";const c=clock(t);return FM.format(D0(dkey(t)))+" · "+c.hm+" "+c.ap}
const offStr=m=>"UTC"+(m<0?"-":"+")+Math.floor(Math.abs(m)/60)+(Math.abs(m)%60?":"+p2(Math.abs(m)%60):"");
const ZN={};
function zname(z){if(ZN[z])return ZN[z];let n="";try{const p=new Intl.DateTimeFormat("ar",{timeZone:z,timeZoneName:"longGeneric"}).formatToParts(0).find(x=>x.type==="timeZoneName");n=p?p.value.replace(/^توقيت\s*/,""):""}catch(e){}
 return ZN[z]=n||z.split("/").pop().replace(/_/g," ")}
const tzLabel=()=>zname(TZ)+" · "+offStr(offMin(TZ));
function setTZ(mode,re){TS.mode=mode;TS.ask=true;store("tz",TS);applyTZ();if(re)route()}
function applyTZ(){TZ=TS.mode==="device"?TZB:(TS.mode!=="riyadh"&&validZone(TS.mode))?TS.mode:TZR;
 $("tz-name").textContent=zname(TZ);$("tz-btn").title="المنطقة الزمنية: "+TZ+" · "+offStr(offMin(TZ))+" — اضغط للتغيير";$("foot-tz").textContent="بتوقيت "+tzLabel()}

/* ---------- favorites ---------- */
const FAV=store("favs")||{};
const isFav=id=>!!FAV[id];
function favCount(){const n=Object.keys(FAV).length,e=$("favn");e.textContent=n;e.hidden=!n}
function toggleFav(id){FAV[id]?delete FAV[id]:FAV[id]=1;store("favs",FAV);favCount();
 document.querySelectorAll('[data-fav="'+id+'"]').forEach(b=>b.setAttribute("aria-pressed",isFav(id)));if(S.r.v==="favs")route()}
const favBtn=id=>h("button",{type:"button",class:"favb","data-fav":id,"aria-pressed":isFav(id),"aria-label":"أضف إلى المفضلة",title:"المفضلة",text:"♥"});

/* ---------- data ---------- */
const info=d=>S.idx.days.find(x=>x.d===d);
function loadDay(d){if(S.days[d])return Promise.resolve(S.days[d]);const i=info(d);if(!i)return Promise.resolve(S.days[d]=[]);
 return S.pend[d]||(S.pend[d]=json("data/days/"+d+".json?v="+encodeURIComponent(i.u)).then(j=>S.days[d]=(j.episodes||[]).map(prep).filter(Boolean)).catch(()=>S.days[d]=[]))}
const hidden=e=>e.is_rerun===true||e.is_new===false||/rerun/.test(e.new_or_rerun||"")||(e.series_info&&e.series_info.is_adult===true);
function prep(e){if(hidden(e))return null;e.t=Date.parse(e.air_time_utc);const si=e.series_info||{};
 e.title_ar=e.title_ar||si.title_ar;e.cover_url=si.cover_url;if(si.episode_total&&!e.episode_total)e.episode_total=si.episode_total;
 if(si.genres&&si.genres.some(g=>/^ecchi$/i.test(g)))S.ecc.add(String(e.anilist_id));
 e.links=links(e);e.hay=norm([e.title,e.title_en,e.title_ar].join(" ")+" "+e.links.map(l=>l.name).join(" "));return e}
function links(e){const out=[],seen={};
 (Array.isArray(e.platform_links)?e.platform_links:[]).forEach(p=>{if(p&&p.name&&safe(p.url)){seen[p.name.toLowerCase()]=1;out.push({name:p.name,url:p.url,lv:p.level==="series"?"s":"e"})}});
 (e.platforms||[]).forEach(p=>{if(typeof p==="string")p={name:p};if(!p.name||seen[p.name.toLowerCase()])return;const u=safe(p.url);
  out.push({name:p.name,url:u,lv:p.level==="episode"?"e":p.level==="series"||(u&&u.replace(/^https?:\/\/[^/]+\/?/,"").length>1)?"s":"h"})});
 return out}
const sxe=(s,e)=>(nz(s)?"S"+p2(+s||0):"")+(nz(e)?"E"+p2(+e||0):"");
function dbs(e){const a=e.anidb||{},t=e.tvdb||{},m=e.tmdb||{},o=[];
 let u=a.eid?"https://anidb.net/episode/"+a.eid:safe(a.url);const aid=a.aid||e.anidb_id;if(!u&&aid)u="https://anidb.net/anime/"+aid;
 o.push({n:"AniDB",u,num:nz(a.episode_no)?"ح "+a.episode_no:"",s:!/\/episode\//.test(u||"")});
 u=safe(t.url)||(t.episode_id?"https://thetvdb.com/dereferrer/episode/"+t.episode_id:"");let s=!u;
 if(!u&&(t.series_id||e.tvdb_id))u="https://thetvdb.com/dereferrer/series/"+(t.series_id||e.tvdb_id);
 o.push({n:"TVDB",u,s,num:sxe(nz(t.season)?t.season:t.predicted_season,nz(t.episode)?t.episode:t.predicted_episode)});
 u=safe(m.url);s=false;const tv=m.tv_id||e.tmdb_id;if(!u&&tv){u="https://www.themoviedb.org/tv/"+tv;s=true}if(!u&&m.movie_id)u="https://www.themoviedb.org/movie/"+m.movie_id;
 o.push({n:"TMDB",u,s,num:sxe(nz(m.season)?m.season:m.predicted_season,nz(m.episode)?m.episode:m.predicted_episode)});
 return o}
const BRAND=[["crunchyroll","#f47521"],["youtube","#ff0033"],["netflix","#e50914"],["bilibili","#00a1d6"],["iqiyi","#00cc4c"],["prime","#00a8e1"],["amazon","#00a8e1"],["hidive","#00aeef"],["hulu","#1ce783"],["disney","#3a6bff"],["tencent","#ff7a00"],["wetv","#ff7a00"],["youku","#2a8cff"],["shahid","#0bb8a9"],["tubi","#8b5cff"]];
function brand(n){n=(n||"").toLowerCase().replace(/\s+/g,"");for(let i=0;i<BRAND.length;i++)if(n.indexOf(BRAND[i][0])>=0)return BRAND[i][1];return"var(--ac)"}
function ltr(t){return h("bdi",{dir:"ltr",class:"code",text:t})}
function lk(e){
 const w=h("div",{class:"lk"}),p=h("div",{class:"lg lg-p","aria-label":"المنصات الرسمية"}),d=h("div",{class:"lg lg-d","aria-label":"قواعد البيانات"});
 e.links.slice().sort((x,y)=>(x.lv==="e"?0:1)-(y.lv==="e"?0:1)).forEach(l=>{const lab=l.lv==="e"?"صفحة الحلقة":l.lv==="s"?"صفحة المسلسل":"الموقع الرسمي";
  p.append(h(l.url?"a":"span",{class:"pbtn "+(l.lv==="e"?"ep":"se"),href:l.url||null,target:l.url?"_blank":null,rel:l.url?"noopener noreferrer":null,title:l.name+" — "+lab},
   h("i",{class:"dot",style:"--pc:"+brand(l.name)}),h("bdi",{dir:"ltr",text:l.name.replace(/^Amazon /,"")}),h("small",{class:"lv",text:l.lv==="e"?"الحلقة":l.lv==="s"?"المسلسل":"الموقع"})))});
 if(p.firstChild)w.append(p);
 dbs(e).forEach(x=>d.append(x.u?h("a",{class:"dbtn"+(x.s?" se":""),href:x.u,target:"_blank",rel:"noopener noreferrer",title:x.n+(x.s?" — صفحة العمل (رابط الحلقة لم يُطابق بعد)":" — صفحة الحلقة")},
   h("i",{class:"dot db-"+x.n.toLowerCase()}),h("bdi",{dir:"ltr",text:x.n}),x.num?ltr(x.num.replace(/^ح /,"#")):null)
  :h("span",{class:"dbtn na",title:x.n+": لم تُطابق هذه الحلقة بعد"},h("i",{class:"dot"}),h("bdi",{dir:"ltr",text:x.n}),h("small",{class:"lv",text:"غير مطابق"}))));
 w.append(d);return w}

/* ---------- covers (local webp thumbnails, AniList URL as fallback) ---------- */
const isSoft=id=>S.ecc.has(String(id));
const DEF_CV="c/default.webp";
function cover(id,name,remote,tag){const w=h(tag||"span",{class:"cv"+(isSoft(id)?" soft":""),href:tag?"#/series/"+id:null,"aria-label":tag?name:null});
 const src=(S.have.has(String(id))?"c/"+id+".webp":safe(remote))||DEF_CV;
 const im=h("img",{src,alt:"",width:75,height:106,loading:"lazy",decoding:"async",referrerpolicy:"no-referrer"});
 im.onerror=()=>{if(im.getAttribute("src")!==DEF_CV){im.src=DEF_CV;w.classList.add("def")}else im.onerror=null};if(src===DEF_CV)w.classList.add("def");
 w.append(im);return w}
const loadEcchi=()=>S.eccp||(S.eccp=json("c/idx.json?v="+minute()).then(j=>{(j.c||[]).forEach(x=>S.have.add(String(x)));(j.e||[]).forEach(x=>S.ecc.add(String(x)))}).catch(()=>{}));

/* ---------- status pills ---------- */
function cdp(ms){const s=Math.max(0,Math.floor(ms/1e3));return{d:Math.floor(s/86400),h:Math.floor(s%86400/3600),m:Math.floor(s%3600/60),s:s%60}}
function until(ms){const x=cdp(ms);return x.d?x.d+" ي "+x.h+" س":x.h?x.h+" س "+x.m+" د":x.m+" د"}
function pill(el,now){const t=+el.dataset.t,d=t-now;let c="later",x="🗓 قادمة";
 if(d<=0){const m=Math.floor(-d/6e4);if(-d<HR){c="just";x=m<1?"● صدرت الآن":"● قبل "+m+" د"}else{c="aired";x="✓ صدرت"}}else if(d<DAY){c="soon";x="⏳ بعد "+until(d)}
 el.className="pill "+c;if(el.textContent!==x)el.textContent=x}
const pillEl=t=>{const e=h("span",{"data-t":t,"data-p":""});pill(e,Date.now());return e};

/* ---------- views ---------- */
const T=e=>e.title_ar||e.title_en||e.title||"";
function card(e,now){const c=clock(e.t),alt=[e.title_en,e.title].filter((x,i,a)=>x&&x!==T(e)&&a.indexOf(x)===i)[0];
 return h("article",{class:"card"},cover(e.anilist_id,T(e),e.cover_url,"a"),
  h("div",{class:"cb"},h("div",{class:"r1"},h("span",{class:"tm"},c.hm,h("small",{text:c.ap})),pillEl(e.t),favBtn(e.anilist_id)),
   h("div",{class:"ttl"},h("a",{href:"#/series/"+e.anilist_id,text:T(e)})),alt?h("p",{class:"alt",text:alt}):null,
   h("div",null,h("span",{class:"tg e"},"الحلقة ",h("bdi",{dir:"ltr",text:String(e.episode)+(e.episode_total?" / "+e.episode_total:"")})),e.season?h("span",{class:"tg",text:e.season}):null,e.verification_level>=2?h("span",{class:"tg",text:"✔ موثّقة"}):null),lk(e)))}
function paged(box,items,mk,step){let n=0;const more=h("div",{class:"more"});
 (function next(){items.slice(n,n+step).forEach(x=>box.append(mk(x)));n+=step;more.textContent="";
  if(n<items.length)more.append(h("button",{type:"button",class:"btn",text:"عرض المزيد ("+(items.length-n)+")"}));
  if(more.firstChild)more.firstChild.onclick=next})();
 box.after(more)}
const empty=t=>h("div",{class:"empty",text:t});
function localEps(k){const out=[],seen={};rFiles(k).forEach(d=>(S.days[d]||[]).forEach(e=>{if(!seen[e.id]&&dkey(e.t)===k){seen[e.id]=1;out.push(e)}}));return out.sort((a,b)=>a.t-b.t)}
function allLoaded(){return[].concat(...Object.values(S.days))}
function nextUp(now){let n=null;allLoaded().forEach(e=>{if(e.t>now&&(!n||e.t<n.t))n=e});return n}
function localKeys(){const s={};S.idx.days.forEach(x=>{s[dkey(wallToUtc(x.d,TZR))]=1;s[dkey(wallToUtc(addDays(x.d,1),TZR)-1e3)]=1});return Object.keys(s).sort()}
function dayLabel(k){const t=today();return k===t?"اليوم":k===addDays(t,-1)?"أمس":k===addDays(t,1)?"غدًا":FW.format(D0(k))}

function vHome(root,r){const nk=today(),k=r.d||nk,now=Date.now(),ld=l=>Promise.all(l.filter((d,i,a)=>a.indexOf(d)===i&&info(d)).map(loadDay));
 return ld(rFiles(k)).then(()=>{const nx=S.idx.days.map(x=>x.d).filter(d=>d>rkey(now)).sort()[0];return k===nk&&!nextUp(now)&&nx?ld([nx]):0}).then(()=>{
  if(S.tok!==r.tok)return;const nx=k===nk&&nextUp(now);root.textContent="";
  if(nx)root.append(h("div",{class:"nextbox"},cover(nx.anilist_id,T(nx),nx.cover_url),h("div",{class:"t"},h("small",{class:"muted",text:"الحلقة القادمة"}),h("b",{text:T(nx)}),h("small",{class:"muted",text:"الحلقة "+nx.episode+" · "+stamp(nx.air_time_utc)})),h("span",{class:"cd","data-cd":nx.t})));
  const tabs=h("nav",{class:"tabs","aria-label":"الأيام"});localKeys().forEach(x=>tabs.append(h("a",{href:x===nk?"#/":"#/day/"+x,class:x===k?"on":null,"aria-current":x===k?"page":null},h("b",{text:dayLabel(x)}),h("small",{text:FM.format(D0(x))}))));
  const head=h("div",{class:"hd"},h("h2",{text:FL.format(D0(k))}));
  const q=h("input",{type:"search",id:"q",placeholder:"ابحث بالاسم أو المنصة…",value:S.q,"aria-label":"بحث",autocomplete:"off"});
  const fb=h("button",{type:"button",class:"chip","aria-pressed":S.fav,text:"♥ المفضلة فقط"});
  const count=h("p",{class:"count"}),box=h("div",{class:"list"}),holder=h("div");
  function fill(){const nq=norm(S.q),all=localEps(k),now=Date.now();
   const l=all.filter(e=>(!S.fav||isFav(e.anilist_id))&&(!nq||e.hay.indexOf(nq)>=0));
   const done=all.filter(e=>e.t<=now).length;count.textContent=all.length?l.length+" من "+all.length+" حلقة · صدر "+done:"";
   box.textContent="";holder.textContent="";
   if(!l.length){holder.append(empty(all.length?"لا توجد حلقات مطابقة في هذا اليوم.":"لا توجد حلقات في هذا اليوم."));if(nq)holder.append(h("p",{class:"more"},h("a",{class:"btn",href:"#/shows",text:"ابحث في كل الأعمال"})));return}
   holder.append(box);paged(box,l,e=>card(e,now),24)}
  let tm;q.oninput=()=>{clearTimeout(tm);tm=setTimeout(()=>{S.q=q.value;fill()},120)};
  fb.onclick=()=>{S.fav=!S.fav;fb.setAttribute("aria-pressed",S.fav);fill()};
  root.append(head,tabs,h("div",{class:"filt"},q,fb),count,holder);fill();
  const a=tabs.querySelector(".on");if(a&&a.scrollIntoView)a.scrollIntoView({inline:"center",block:"nearest"});
  document.title=(k===nk?"":FL.format(D0(k))+" — ")+"رسومي — أحدث حلقات الأنمي بتوقيت الرياض"})}

function vWeek(root,r){root.append(h("div",{class:"hd"},h("h2",{text:"الجدول الأسبوعي"}),h("span",{class:"muted",text:"اضغط على اليوم لعرض حلقاته"})));
 const nk=today();document.title="الجدول الأسبوعي — رسومي";
 localKeys().filter(k=>k>=addDays(nk,-1)).forEach(k=>{const ul=h("ul"),sm=h("small"),d=h("details",{class:"wk",open:k===nk}),filled=()=>{
   Promise.all(rFiles(k).map(loadDay)).then(()=>{if(S.tok!==r.tok||ul.firstChild)return;const l=localEps(k),now=Date.now();sm.textContent=l.length+" حلقة";
    if(!l.length)ul.append(h("li",{class:"muted",text:"لا توجد حلقات."}));
    l.forEach(e=>{const c=clock(e.t);ul.append(h("li",{class:e.t<now?"past":null},h("time",null,c.hm+" "+c.ap),h("span",null,h("a",{href:"#/series/"+e.anilist_id,text:T(e)})," ",h("span",{class:"tg e",text:"ح "+e.episode}))))})})};
  d.append(h("summary",null,dayLabel(k)+" · "+FM.format(D0(k)),sm),ul);d.addEventListener("toggle",()=>{if(d.open)filled()});root.append(d);if(d.open)filled()})}

const cnt=s=>+s.latest_aired_episode||+s.episode_total||0;
function stOf(s){return s.next_air_time_utc||s.status==="RELEASING"?"airing":/FINISHED/.test(s.status)?"done":/NOT_YET/.test(s.status)?"soon":"airing"}
const STL={airing:"يُعرض",done:"مكتمل",soon:"قادم"};
function tile(s){const name=s.title_ar||s.title_en||s.title,n=cnt(s),nx=s.next_air_time_utc;
 return h("a",{class:"tile",href:"#/series/"+s.anilist_id},cover(s.anilist_id,name,s.cover_url),h("b",{text:name}),
  h("small",{text:(n?n+(s.episode_total&&s.episode_total!==n?" / "+s.episode_total:"")+" حلقة":"")+(nx?" · "+STL.airing:" · "+STL[stOf(s)])}),
  nx?h("small",{text:"القادمة ح"+s.next_episode+" · "+stamp(nx)}):null)}
function loadSL(){return S.slp||(S.slp=json("data/series/index.json?v="+minute()).then(a=>S.sl=(Array.isArray(a)?a:[]).filter(x=>x&&x.anilist_id!=null&&!/^\d+\s*[-–—]\s*\d+$/.test(String(x.latest_aired_episode==null?"":x.latest_aired_episode).trim()))).catch(()=>{S.slp=null;return null}))}
const SH={q:"",st:"",sort:"next"};
function vShows(root,r,favs){return Promise.all([loadSL(),loadEcchi()]).then(()=>{if(S.tok!==r.tok)return;
 if(!S.sl){root.append(empty("تعذّر تحميل قائمة الأعمال. حاول لاحقًا."));return}
 root.append(h("div",{class:"hd"},h("h2",{text:favs?"♥ المفضلة":"الأعمال"}),h("span",{class:"muted",text:favs?"أعمالك المفضلة وموعد حلقتها القادمة":"اضغط على اسم العمل لعرض كل حلقاته ومواعيدها"})));
 document.title=(favs?"المفضلة":"الأعمال")+" — رسومي";
 const list=S.sl.filter(s=>!favs||isFav(s.anilist_id)).map(s=>(s.hay=s.hay||norm([s.title,s.title_en,s.title_ar].join(" ")),s));
 if(favs&&!list.length){root.append(empty("لم تضف أي عمل إلى المفضلة بعد. اضغط ♥ على أي بطاقة."));return}
 const q=h("input",{type:"search",placeholder:"ابحث بالاسم، أو بعدد الحلقات (مثال: 100 أو 100+)",value:SH.q,"aria-label":"بحث في الأعمال",autocomplete:"off"});
 const st=h("select",{"aria-label":"الحالة"},[["","كل الحالات"],["airing","يُعرض"],["soon","قادم"],["done","مكتمل"]].map(x=>h("option",{value:x[0],selected:SH.st===x[0]?"":null,text:x[1]})));
 const so=h("select",{"aria-label":"الترتيب"},[["next","⇅ أقرب حلقة قادمة"],["alpha","⇅ أبجديًا"],["count","⇅ عدد الحلقات"]].map(x=>h("option",{value:x[0],selected:SH.sort===x[0]?"":null,text:x[1]})));
 const count=h("p",{class:"count"}),box=h("div",{class:"tiles"}),holder=h("div");
 function fill(){const toks=SH.q.trim().split(/\s+/).filter(Boolean);
  let l=list.filter(s=>(!SH.st||stOf(s)===SH.st)&&toks.every(t=>{const m=/^(\d+)(\+?)$/.exec(t);if(m&&(m[2]?cnt(s)>=+m[1]:cnt(s)===+m[1]))return true;return norm(t).split(" ").every(w=>s.hay.indexOf(w)>=0)}));
  const nm=s=>s.title_ar||s.title_en||s.title||"";
  l.sort(SH.sort==="count"?(a,b)=>cnt(b)-cnt(a):SH.sort==="alpha"?(a,b)=>nm(a).localeCompare(nm(b),"ar"):(a,b)=>(Date.parse(a.next_air_time_utc)||9e15)-(Date.parse(b.next_air_time_utc)||9e15)||nm(a).localeCompare(nm(b),"ar"));
  count.textContent=l.length+" عمل";box.textContent="";holder.textContent="";
  if(!l.length){holder.append(empty("لا توجد أعمال مطابقة."));return}holder.append(box);paged(box,l,tile,48)}
 let tm;q.oninput=()=>{clearTimeout(tm);tm=setTimeout(()=>{SH.q=q.value;fill()},120)};st.onchange=()=>{SH.st=st.value;fill()};so.onchange=()=>{SH.sort=so.value;fill()};
 root.append(h("div",{class:"filt"},q,st,so),count,holder);fill()})}

const SEASON={WINTER:"شتاء",SPRING:"ربيع",SUMMER:"صيف",FALL:"خريف"},STAT={RELEASING:"يُعرض الآن",FINISHED:"مكتمل",NOT_YET_RELEASED:"لم يبدأ",HIATUS:"متوقف مؤقتًا",CANCELLED:"ملغى"};
function vSeries(root,r){const id=r.id;
 return Promise.all([S.files[id]?S.files[id]:json("data/series/"+encodeURIComponent(id)+".json?v="+minute()).then(j=>S.files[id]=j).catch(()=>null),loadEcchi()]).then(([f])=>{if(S.tok!==r.tok)return;
  root.append(h("a",{class:"back",href:"#/shows",text:"→ كل الأعمال"}));
  const live=allLoaded().filter(e=>String(e.anilist_id)===String(id)),si=f&&f.series_info||(live[0]&&live[0].series_info)||{},now=Date.now(),map={};
  if(si.is_adult===true||(!f&&!live.length)){root.append(empty("لا توجد حلقات محفوظة لهذا العمل."));return}
  if(si.genres&&si.genres.some(g=>/^ecchi$/i.test(g)))S.ecc.add(String(id));
  ((f&&f.episodes)||[]).forEach(x=>{if(!x||x.episode==null||hidden(x)||/^\d+\s*[-–—]\s*\d+$/.test(String(x.episode).trim()))return;const e=Object.assign({},x);e.id=x.id||"al"+id+"-e"+x.episode;e.anilist_id=id;e.series_info=null;map[x.episode]=e});
  live.forEach(d=>{const e=Object.assign({},map[d.episode]||{},d);map[d.episode]=e});
  const eps=Object.keys(map).map(k=>{const e=map[k];e.t=Date.parse(e.air_time_utc);if(!e.links)e.links=links(e);e.ep_title=(e.episode_info&&(e.episode_info.title_ar||e.episode_info.title_en))||"";return e}).sort((a,b)=>b.episode-a.episode);
  const first=live[0]||{},title=si.title_ar||first.title_ar||first.title_en||first.title||(f&&eps[0]&&eps[0].title)||"عمل رقم "+id,
   alt=[si.title_en||first.title_en,si.title||first.title||(eps[0]&&eps[0].title)].filter((x,i,a)=>x&&x!==title&&a.indexOf(x)===i);
  document.title=title+" — رسومي";
  const cv=cover(id,title,si.cover_url);cv.onclick=()=>cv.classList.toggle("show");
  const facts=[];const add=(a,b)=>b&&facts.push(h("div",null,h("span",{text:a+": "}),b));
  add("الاستوديو",(si.studios||[]).join("، "));add("التقييم",si.score_anilist?si.score_anilist+"/100":"");add("الحالة",STAT[si.status]||si.status);
  add("الموسم",[SEASON[si.season]||si.season,si.year].filter(Boolean).join(" "));add("النوع",si.format&&String(si.format).replace(/_/g," "));
  add("الحلقات",(si.episode_total?si.episode_total+" حلقة · ":"")+eps.length+" في الأرشيف");
  root.append(h("div",{class:"head"},cv,h("div",null,h("h2",{text:title}),alt.length?h("p",{class:"alt",text:alt.join(" · ")}):null,h("div",null,(si.genres||[]).map(g=>h("span",{class:"tg",text:g}))),h("p",null,favBtn(id)))));
  root.append(h("div",{class:"facts"},facts));
  const syn=(si.synopsis_ar||si.synopsis_en||"").replace(/<[^>]+>/g,"");
  if(syn){const p=h("p",{class:syn.length>300?"cl":null,text:syn}),b=syn.length>300?h("button",{type:"button",class:"btn",text:"اقرأ المزيد"}):null;if(b)b.onclick=()=>{b.textContent=p.classList.toggle("cl")?"اقرأ المزيد":"عرض أقل"};root.append(h("div",{class:"syn"},p,b))}
  root.append(h("p",null,h("a",{class:"dbtn",href:"https://anilist.co/anime/"+id,target:"_blank",rel:"noopener noreferrer",text:"AniList ↗"})," ",first.mal_id?h("a",{class:"dbtn",href:"https://myanimelist.net/anime/"+first.mal_id,target:"_blank",rel:"noopener noreferrer",text:"MyAnimeList ↗"}):null));
  const nxt=eps.filter(e=>e.t>now).sort((a,b)=>a.t-b.t),nx=nxt[0],aired=eps.filter(e=>e.t<=now||isNaN(e.t)),row=e=>{const c=isNaN(e.t)?null:clock(e.t);
   return h("li",{class:"er"+(e===nx?" next":"")+(String(r.hl)===String(e.episode)?" hl":""),id:"e"+e.episode},h("div",{class:"no"},h("small",{text:"الحلقة"}),String(e.episode)),
    h("div",{class:"cb"},h("div",{class:"r1"},e.ep_title?h("b",{text:e.ep_title}):null,isNaN(e.t)?h("span",{class:"pill",text:"الموعد غير معروف"}):pillEl(e.t)),
     c?h("div",{class:"small",text:FL.format(D0(dkey(e.t)))+" · "+c.hm+" "+c.ap+" ("+tzLabel()+")"}):null,
     e.links.length||dbs(e).some(d=>d.u)?lk(e):h("div",{class:"small",text:"روابط المنصات وقواعد البيانات لهذه الحلقة لم تُطابق بعد."})))};
  root.append(h("h3",{class:"sec",text:"كل الحلقات ("+eps.length+")"}));
  if(nxt.length){const d=h("details",{class:"later",open:nxt.length<=2||null},h("summary",{text:"🗓 حلقات قادمة ("+nxt.length+")"}),h("ul",{class:"eps"},nxt.map(row)));root.append(d)}
  const box=h("ul",{class:"eps"});root.append(box);
  if(!aired.length)box.append(h("li",{class:"empty",text:"لا توجد حلقات صادرة في الأرشيف بعد."}));
  else{let step=30;if(r.hl){const i=aired.findIndex(e=>String(e.episode)===String(r.hl));if(i>=step)step=i+5}paged(box,aired,row,step)}
  const sty=live.map(e=>e.story).filter(s=>s&&(s.before&&s.before.length||s.after&&s.after.length||s.side&&s.side.length))[0];
  if(sty){const ol=h("ol",{class:"steps"});(sty.before||[]).forEach(x=>ol.append(h("li",{text:x})));ol.append(h("li",null,h("b",{text:title})," ◀ أنت هنا"));(sty.after||[]).forEach(x=>ol.append(h("li",{text:x})));
   root.append(h("h3",{class:"sec",text:"📖 ترتيب المشاهدة والتسلسل القصصي"}),ol,(sty.side||[]).length?h("ul",null,sty.side.map(x=>h("li",{text:String(x).replace(/^(جانبية|ملحق)\s*:\s*/,"")}))):null)}
  if(r.hl){const el=$("e"+r.hl);if(el)setTimeout(()=>el.scrollIntoView({block:"center"}),50)}})}

/* ---------- routing ---------- */
function parse(){const m=location.hash.replace(/^#\/?/,"").split("/"),k=decodeURIComponent(m[1]||"");
 if(m[0]==="day"&&/^\d{4}-\d{2}-\d{2}$/.test(k))return{v:k===today()?"home":"day",d:k};
 if((m[0]==="series"||m[0]==="anime")&&k)return{v:"series",id:k};
 if(m[0]==="ep"&&k){const x=/^al(\d+)-e(.+)$/.exec(k);if(x)return{v:"series",id:x[1],hl:x[2]}}
 return{v:m[0]==="shows"||m[0]==="week"||m[0]==="favs"?m[0]:"home"}}
function route(){const prev=S.r,r=parse();r.tok=++S.tok;S.r=r;if(!S.idx)return;
 const root=$("view");root.setAttribute("aria-busy","true");
 const nav=r.v==="series"?"shows":r.v==="day"?"home":r.v;document.querySelectorAll("#nav a").forEach(a=>{a.classList.toggle("on",a.dataset.n===nav);a.setAttribute("aria-current",a.dataset.n===nav?"page":"false")});
 if(!prev||prev.v!==r.v||prev.id!==r.id)window.scrollTo(0,0);
 const body=h("div");let p;
 if(r.v==="week")p=vWeek(body,r);else if(r.v==="shows")p=vShows(body,r,false);else if(r.v==="favs")p=vShows(body,r,true);else if(r.v==="series")p=vSeries(body,r);else p=vHome(body,r);
 Promise.resolve(p).catch(e=>{body.textContent="";body.append(empty("حدث خطأ في التحميل. حاول مرة أخرى."))}).then(()=>{if(S.tok!==r.tok)return;
  root.replaceChildren(body);root.setAttribute("aria-busy","false");tick(true)})}

/* ---------- tick (header clock, countdown, pills) ---------- */
let tk=0;
function tick(force){const now=Date.now(),c=clock(now);const t=c.hm+" "+c.ap;if($("clock").textContent!==t)$("clock").textContent=t;
 const cd=document.querySelector("[data-cd]");if(cd){const ms=+cd.dataset.cd-now;if(ms<=0){if(!force)route()}else{const x=cdp(ms);cd.textContent=p2(x.d*24+x.h)+":"+p2(x.m)+":"+p2(x.s)}}
 if(force||++tk%20===0)document.querySelectorAll("[data-p]").forEach(e=>pill(e,now))}

/* ---------- time zone UI ---------- */
const POP=["Asia/Riyadh","Asia/Dubai","Africa/Cairo","Asia/Baghdad","Africa/Casablanca","Europe/Istanbul","Europe/London","Europe/Paris","America/New_York","America/Los_Angeles","Asia/Kolkata","Asia/Tokyo","Australia/Sydney"];
let ALLZ=null;
function tzFill(q){const ul=$("tz-list");ul.textContent="";const nq=norm(q);let l;
 if(!ALLZ){try{ALLZ=Intl.supportedValuesOf("timeZone")}catch(e){ALLZ=POP}}
 if(nq){l=ALLZ.filter(z=>norm(z.replace(/[/_]/g," ")+" "+zname(z)).indexOf(nq)>=0).slice(0,40)}else{l=(TZB!==TZR?["device"]:[]).concat(POP)}
 l.forEach(z=>{const dev=z==="device",zz=dev?TZB:z,mode=dev?"device":zz===TZR?"riyadh":zz,on=TS.mode===mode;
  ul.append(h("li",null,h("button",{type:"button","data-mode":mode,class:on?"on":null,role:"option","aria-selected":on},h("span",{text:(dev?"توقيت جهازي: ":"")+zname(zz)}),h("small",{text:zz+" · "+offStr(offMin(zz))}))))});
 if(!ul.firstChild)ul.append(h("li",{class:"muted",text:"لا توجد نتائج."}))}
function tzOpen(o){const p=$("tz-pop");if(o==null)o=p.hidden;p.hidden=!o;$("tz-btn").setAttribute("aria-expanded",o);if(o){$("tz-q").value="";tzFill("");$("tz-q").focus()}}
function toast(t){const e=$("toast");e.textContent=t;e.hidden=false;clearTimeout(toast.t);toast.t=setTimeout(()=>e.hidden=true,2600)}
function tzInit(){applyTZ();
 if(!TS.ask&&TZB!==TZR&&validZone(TZB)&&offMin(TZB)!==offMin(TZR)){$("tz-banner-t").textContent="يبدو أنك في منطقة زمنية مختلفة ("+zname(TZB)+" · "+offStr(offMin(TZB))+"). هل تريد عرض المواعيد بتوقيتك؟";$("tz-banner").hidden=false}
 $("tz-btn").onclick=ev=>{ev.stopPropagation();tzOpen()};$("tz-q").oninput=function(){tzFill(this.value)};
 $("tz-list").onclick=ev=>{const b=ev.target.closest("[data-mode]");if(!b)return;tzOpen(false);setTZ(b.dataset.mode,true);toast("المنطقة الزمنية: "+tzLabel())};
 document.addEventListener("click",ev=>{if(!$("tz-pop").hidden&&!ev.target.closest("#tz-pop"))tzOpen(false)});
 document.addEventListener("keydown",ev=>{if(ev.key==="Escape"&&!$("tz-pop").hidden){tzOpen(false);$("tz-btn").focus()}});
 $("tz-yes").onclick=()=>{$("tz-banner").hidden=true;setTZ("device",true)};$("tz-no").onclick=()=>{$("tz-banner").hidden=true;setTZ("riyadh",false)}}

/* ---------- boot ---------- */
function themeIcon(){$("theme").textContent=document.documentElement.dataset.theme==="light"?"☀":"☾"}
function credits(){const a=S.idx.attribution;if(Array.isArray(a)&&a.length){const el=$("credits");el.textContent="المصادر: ";a.forEach((x,i)=>{if(i)el.append("، ");el.append(safe(x.url)?h("a",{href:x.url,target:"_blank",rel:"noopener noreferrer",text:x.name}):x.name)})}
 if(S.idx.updated)$("updated").textContent="آخر تحديث للبيانات: "+stamp(S.idx.updated)}
document.addEventListener("click",ev=>{const f=ev.target.closest("[data-fav]");if(f){ev.preventDefault();toggleFav(f.dataset.fav)}});
$("theme").onclick=()=>{const r=document.documentElement,t=r.dataset.theme==="light"?"dark":"light";r.dataset.theme=t;try{localStorage.setItem("rusumi:theme",t)}catch(e){}themeIcon()};
themeIcon();favCount();tzInit();
const c=$("canon");if(c&&/^https?:/.test(location.href))c.href=location.origin+location.pathname;
addEventListener("hashchange",route);
json("data/index.json?v="+minute()).then(idx=>{idx.days=(idx.days||[]).sort((a,b)=>a.d<b.d?1:-1);S.idx=idx;credits();return loadEcchi()}).then(()=>{route();setInterval(tick,1000);
  setInterval(()=>json("data/index.json?v="+minute()).then(i=>{if(i&&i.updated&&i.updated!==S.idx.updated){i.days=(i.days||[]).sort((a,b)=>a.d<b.d?1:-1);S.idx=i;S.days={};S.pend={};S.files={};S.slp=null;credits();route()}}).catch(()=>{}),3*6e4)})
 .catch(()=>{$("view").innerHTML="";$("view").append(empty("تعذّر تحميل البيانات. تحقق من الاتصال وأعد المحاولة."))});
if("serviceWorker"in navigator&&/^https?:/.test(location.protocol))addEventListener("load",()=>navigator.serviceWorker.register("sw.js").catch(()=>{}));
})();
