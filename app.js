/* رسومي — front end (vanilla JS, no build). Data: data/index.json + data/days/YYYY-MM-DD.json (relative paths). */
(function(){
"use strict";
var RY=108e5,DAY=864e5,HOUR=36e5,JUST=HOUR,LIVEWIN=3*HOUR;
var $=function(i){return document.getElementById(i)};
var RM=window.matchMedia&&matchMedia("(prefers-reduced-motion: reduce)").matches;
var FINE=window.matchMedia&&matchMedia("(hover:hover) and (pointer:fine)").matches;
var S={idx:null,days:{},pend:{},route:null,q:"",pl:"",kind:"",fresh:"",fav:false,sort:"time",sig:"",aired:{},media:{},first:true,open:null};

/* ---------- small helpers ---------- */
function h(t,a){var e=document.createElement(t);if(a)for(var k in a){var v=a[k];if(v==null||v===false)continue;
  if(k==="class")e.className=v;else if(k==="text")e.textContent=v;else if(k==="style")e.setAttribute("style",v);else e.setAttribute(k,v===true?"":v)}
 for(var i=2;i<arguments.length;i++){var c=arguments[i];if(c==null||c===false)continue;
  if(Array.isArray(c))c.forEach(function(x){if(x!=null&&x!==false)e.appendChild(typeof x==="string"?document.createTextNode(x):x)});
  else e.appendChild(typeof c==="string"||typeof c==="number"?document.createTextNode(String(c)):c)}return e}
function p2(n){return n<10?"0"+n:""+n}
function dkey(t){var d=new Date(shifted(t));return d.getUTCFullYear()+"-"+p2(d.getUTCMonth()+1)+"-"+p2(d.getUTCDate())}
function rkey(t){var d=new Date(t+RY);return d.getUTCFullYear()+"-"+p2(d.getUTCMonth()+1)+"-"+p2(d.getUTCDate())}
function clock(t){var d=new Date(shifted(t)),H=d.getUTCHours(),h12=H%12||12;return{hm:h12+":"+p2(d.getUTCMinutes()),h24:p2(H)+":"+p2(d.getUTCMinutes()),ap:H<12?"ص":"م"}}
var fd=new Intl.DateTimeFormat("ar-u-ca-gregory-nu-latn",{weekday:"long",day:"numeric",month:"long",year:"numeric",timeZone:"UTC"});
var fwd=new Intl.DateTimeFormat("ar-u-ca-gregory-nu-latn",{weekday:"long",timeZone:"UTC"});
var fdm=new Intl.DateTimeFormat("ar-u-ca-gregory-nu-latn",{day:"numeric",month:"short",timeZone:"UTC"});
function dlabel(k,nk){var diff=Math.round((Date.parse(k)-Date.parse(nk))/DAY);return{diff:diff,rel:diff===0?"اليوم":diff===-1?"أمس":diff===1?"غدًا":"",txt:fd.format(new Date(k+"T00:00:00Z")),wd:fwd.format(new Date(k+"T00:00:00Z")),dm:fdm.format(new Date(k+"T00:00:00Z"))}}
function stamp(iso){var t=Date.parse(iso);if(isNaN(t))return iso;var c=clock(t);return fdm.format(new Date(dkey(t)+"T00:00:00Z"))+" · "+c.hm+" "+c.ap}
function cdParts(ms){var s=Math.max(0,Math.floor(ms/1e3));return{d:Math.floor(s/86400),h:Math.floor(s%86400/3600),m:Math.floor(s%3600/60),s:s%60}}
function cd(ms){var x=cdParts(ms),H=x.d*24+x.h;return p2(H)+":"+p2(x.m)+":"+p2(x.s)}
function ago(ms){var m=Math.floor(ms/6e4);if(m<1)return"الآن";if(m<60)return"قبل "+m+" د";var hh=Math.floor(m/60);return"قبل "+hh+" س"+(m%60?" و"+(m%60)+" د":"")}
function today(){return dkey(Date.now())}
function addDays(k,n){var d=new Date(Date.parse(k+"T00:00:00Z")+n*DAY);return d.getUTCFullYear()+"-"+p2(d.getUTCMonth()+1)+"-"+p2(d.getUTCDate())}
// Riyadh-keyed day files that can contain episodes of local day k (a local day spans at most 2 Riyadh days)
function wallToUtc(k,z){var guess=Date.parse(k+"T00:00:00Z");return guess-offMin(z,guess-offMin(z,guess)*6e4)*6e4}
function rFilesFor(k){var st=wallToUtc(k,TZ),en=wallToUtc(addDays(k,1),TZ)-1,a=rkey(st),b=rkey(en);return a===b?[a]:[a,b]}
function ensureLocal(k){return Promise.all(rFilesFor(k).map(loadDay))}
function localEps(k){var out=[],seen={};rFilesFor(k).forEach(function(d){(S.days[d]||[]).forEach(function(e){if(dkey(e.t)===k&&!seen[e.id]){seen[e.id]=1;out.push(e)}})});return out}
function localCount(k){var f=rFilesFor(k);if(f.length===1){var i=dayInfo(k);return i?Math.max(0,i.n-((S.days[k]&&S.days[k].hid)||0)):0}
 if(f.some(function(d){return dayInfo(d)&&!S.days[d]}))return null;return localEps(k).length}
var KIND={tv:"📡 تلفاز",web:"🌐 ويب",movie:"🎬 فيلم",ova:"💿 OVA",special:"✨ خاص",other:"🎬 أخرى"};
function kg(e){return e.medium==="tv"?"tv":e.medium==="web"?"web":"other"}
function titleOf(e){return e.title_ar||e.title_en||e.title}
function hash(s){var x=0;for(var i=0;i<s.length;i++)x=(x*31+s.charCodeAt(i))|0;return Math.abs(x)}
function store(k,v){try{if(v===undefined)return JSON.parse(localStorage.getItem("rusumi:"+k));localStorage.setItem("rusumi:"+k,JSON.stringify(v))}catch(e){return null}}
/* ---------- time zones ---------- */
var TZR="Asia/Riyadh";
function detZone(){try{return Intl.DateTimeFormat().resolvedOptions().timeZone||TZR}catch(e){return TZR}}
var TZB=detZone();
var TZS={mode:(store("tz")||{}).mode||"riyadh",ask:(store("tz")||{}).ask||false};
var TZ=TZR,TZoffR=0,OFFC={};
var TZAR={"Asia/Riyadh":"الرياض","Asia/Makkah":"مكة المكرمة","Asia/Dubai":"دبي","Asia/Kuwait":"الكويت","Asia/Qatar":"الدوحة","Asia/Bahrain":"المنامة","Asia/Muscat":"مسقط","Asia/Aden":"عدن","Asia/Baghdad":"بغداد","Asia/Amman":"عمّان","Asia/Beirut":"بيروت","Asia/Damascus":"دمشق","Asia/Jerusalem":"القدس","Africa/Cairo":"القاهرة","Africa/Khartoum":"الخرطوم","Africa/Tripoli":"طرابلس","Africa/Tunis":"تونس","Africa/Algiers":"الجزائر","Africa/Casablanca":"الدار البيضاء","Europe/Istanbul":"إسطنبول","Asia/Istanbul":"إسطنبول",
 "Europe/London":"لندن","Europe/Paris":"باريس","Europe/Berlin":"برلين","Europe/Madrid":"مدريد","Europe/Rome":"روما","Europe/Amsterdam":"أمستردام","Europe/Brussels":"بروكسل","Europe/Vienna":"فيينا","Europe/Zurich":"زيورخ","Europe/Stockholm":"ستوكهولم","Europe/Oslo":"أوسلو","Europe/Copenhagen":"كوبنهاغن","Europe/Helsinki":"هلسنكي","Europe/Warsaw":"وارسو","Europe/Athens":"أثينا","Europe/Bucharest":"بوخارست","Europe/Kyiv":"كييف","Europe/Kiev":"كييف","Europe/Moscow":"موسكو","Europe/Dublin":"دبلن","Europe/Lisbon":"لشبونة",
 "America/New_York":"نيويورك","America/Chicago":"شيكاغو","America/Denver":"دنفر","America/Phoenix":"فينيكس","America/Los_Angeles":"لوس أنجلوس","America/Toronto":"تورونتو","America/Vancouver":"فانكوفر","America/Mexico_City":"مكسيكو سيتي","America/Sao_Paulo":"ساو باولو","America/Argentina/Buenos_Aires":"بوينس آيرس","America/Bogota":"بوغوتا","America/Lima":"ليما","America/Santiago":"سانتياغو",
 "Asia/Tehran":"طهران","Asia/Karachi":"كراتشي","Asia/Kolkata":"نيودلهي / مومباي","Asia/Calcutta":"نيودلهي / مومباي","Asia/Dhaka":"دكا","Asia/Jakarta":"جاكرتا","Asia/Bangkok":"بانكوك","Asia/Kuala_Lumpur":"كوالالمبور","Asia/Singapore":"سنغافورة","Asia/Shanghai":"شنغهاي / بكين","Asia/Hong_Kong":"هونغ كونغ","Asia/Taipei":"تايبيه","Asia/Seoul":"سيول","Asia/Tokyo":"طوكيو","Asia/Manila":"مانيلا",
 "Australia/Sydney":"سيدني","Australia/Melbourne":"ملبورن","Australia/Perth":"بيرث","Pacific/Auckland":"أوكلاند","Africa/Johannesburg":"جوهانسبرغ","Africa/Lagos":"لاغوس","Africa/Nairobi":"نيروبي","UTC":"التوقيت العالمي"};
function tzCity(z){if(TZAR[z])return TZAR[z];var p=String(z).split("/");return(p[p.length-1]||z).replace(/_/g," ")}
function validZone(z){try{new Intl.DateTimeFormat("en",{timeZone:z});return true}catch(e){return false}}
function dtf(z){return new Intl.DateTimeFormat("en-US",{timeZone:z,hourCycle:"h23",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit"})}
var DTF={};
function zp(t,z){var f=DTF[z]||(DTF[z]=dtf(z)),o={};f.formatToParts(new Date(t)).forEach(function(x){o[x.type]=x.value});
 return{y:+o.year,m:+o.month,d:+o.day,H:(+o.hour)%24,M:+o.minute,S:+o.second}}
function offMin(z,t){t=Math.floor((t==null?Date.now():t)/6e4)*6e4;var k=z+"|"+t;if(OFFC[k]!=null)return OFFC[k];
 var p=zp(t,z),v=Math.round((Date.UTC(p.y,p.m-1,p.d,p.H,p.M,p.S)-t)/6e4);OFFC[k]=v;return v}
function offEl(z){return h("bdi",{text:offStr(offMin(z))})}
function offStr(m){var s=m<0?"-":"+",a=Math.abs(m);return"UTC"+s+Math.floor(a/60)+(a%60?":"+p2(a%60):"")}
function keyOf(p){return p.y+"-"+p2(p.m)+"-"+p2(p.d)}
function shifted(t){return t+offMin(TZ,t)*6e4}          // fake-UTC ms whose UTC fields are the zoned wall clock
function setTZ(mode,rerender){TZS.mode=mode;TZS.ask=true;store("tz",TZS);
 TZ=mode==="device"?TZB:mode==="riyadh"?TZR:validZone(mode)?mode:TZR;
 TZoffR=offMin(TZR)-offMin(TZ);
 document.documentElement.dataset.tz=TZ;tzUI();
 if(rerender&&S.idx){var r=S.route;if(r.v==="day"&&r.d===today())r={v:"home"};ensureDays().then(ensureNext).then(needNeighbours).then(function(){render(false);setUpdated()})}}
function tzLabel(){return tzCity(TZ)+" · "+offStr(offMin(TZ))}
function zEq(a,b){return a===b||offMin(a)===offMin(b)&&tzCity(a)===tzCity(b)}
function safeUrl(u){return typeof u==="string"&&/^https?:\/\//i.test(u)?u:""}
function ext(href,cls,kids,title){return h("a",{href:href,target:"_blank",rel:"noopener noreferrer",class:cls,title:title},kids)}

/* ---------- "new since your last visit" ---------- */
// Baseline = the previous visit, kept stable for 30 min so reloads within a session don't wipe the markers.
var VIS=(function(){var now=Date.now(),v=store("visit")||{};
 if(!v.cur){v={cur:now,prev:0}}else if(now-v.cur>30*6e4){v={cur:now,prev:v.cur}}
 store("visit",v);return v.prev||0})();
function isSince(e,now){now=now||Date.now();return !!VIS&&e.t>VIS&&e.t<=now}

/* ---------- favorites ---------- */
var FAV=store("favs")||{};
function isFav(id){return !!FAV[id]}
function toggleFav(id){if(FAV[id])delete FAV[id];else FAV[id]=1;store("favs",FAV);favCount();
 document.querySelectorAll('[data-fav="'+id+'"]').forEach(function(b){b.classList.toggle("on",isFav(id));b.setAttribute("aria-pressed",isFav(id));if(!RM){b.classList.remove("pop");void b.offsetWidth;b.classList.add("pop")}});
 if(S.fav)render(true)}
function favCount(){var n=Object.keys(FAV).length;$("favn").textContent=n;var b=$("bn-favn");if(b){b.textContent=n;b.hidden=!n}}

/* ---------- data (lazy, cached in memory) ---------- */
function getJSON(u){return fetch(u,{cache:"default"}).then(function(r){if(!r.ok)throw new Error(r.status);return r.json()})}
function loadIndex(){return getJSON("data/index.json?v="+Math.floor(Date.now()/6e4))}
function dayInfo(d){for(var i=0;i<S.idx.days.length;i++)if(S.idx.days[i].d===d)return S.idx.days[i]}
function allDays(){return S.idx.days.map(function(x){return x.d}).sort()}
function loadDay(d,force){
 if(S.days[d]&&!force)return Promise.resolve(S.days[d]);
 var inf=dayInfo(d);if(!inf){S.days[d]=S.days[d]||[];return Promise.resolve(S.days[d])}
 if(S.pend[d])return S.pend[d];
 return S.pend[d]=getJSON("data/days/"+d+".json?v="+encodeURIComponent(inf.u)).then(function(j){
  var all=(j.episodes||[]).map(prep);S.days[d]=all.filter(function(e){return !isMarathon(e)});S.days[d].hid=all.length-S.days[d].length;S.days[d].u=inf.u;delete S.pend[d];wantMedia(S.days[d]);fillPlatforms();return S.days[d]
 }).catch(function(){delete S.pend[d];S.days[d]=S.days[d]||[];return S.days[d]});
}
// rerun marathons (whole-season blocks like "1-26", or no real number) are not episodes: the reviewer flags them is_rerun:true;
// older published files only carry is_new:false, so a range/non-numeric episode label with is_new:false is treated the same way
function isMarathon(e){return e.is_rerun===true||e.is_new===false||(typeof e.new_or_rerun==="string"&&e.new_or_rerun.indexOf("rerun")>=0)}
function prep(e){
 e.t=Date.parse(e.air_time_utc);
 e.platforms=(e.platforms||[]).map(function(p){return typeof p==="string"?{name:p,url:""}:p});
 // episode-level watch links (platform_links) first; a plain platform entry is only the fallback for platforms not covered
 var pl=Array.isArray(e.platform_links)?e.platform_links.filter(function(p){return p&&p.name&&safeUrl(p.url)}):[],seen={};
 e.links=[];
 pl.forEach(function(p){seen[p.name.toLowerCase()]=1;e.links.push({name:p.name,url:safeUrl(p.url),level:p.level==="series"?"series":"episode",region:p.region||"",note:p.note||""})});
 e.platforms.forEach(function(p){if(seen[(p.name||"").toLowerCase()])return;var u=safeUrl(p.url),lv=p.level==="episode"||p.level==="series"?p.level:"home";
  if(lv==="home"&&u&&u.replace(/^https?:\/\/[^\/]+\/?/,"").length>1)lv="series";
  e.links.push({name:p.name,url:u,level:lv,region:p.region||""})});
 var s=e.story=e.story||{};s.before=s.before||[];s.after=s.after||[];s.side=s.side||[];
 e.is_new=e.is_new!==false;
 if(e.series_info){seedMedia(e.anilist_id,e.series_info);if(!e.title_ar&&e.series_info.title_ar)e.title_ar=e.series_info.title_ar}
 e.hay=norm([e.title,e.title_en,e.title_ar].join(" "))+" "+[e.title,e.title_en,e.title_ar].concat(e.links.map(function(p){return p.name})).join(" ").toLowerCase();return e}
function loaded(){var a=[];Object.keys(S.days).forEach(function(k){a=a.concat(S.days[k])});return a}

/* ---------- AniList cover art (public GraphQL, cached in localStorage) ---------- */
var MC=store("al1")||{},MQ={},mTimer=null,MTTL=3*DAY;
Object.keys(MC).forEach(function(k){if(Date.now()-MC[k].ts<MTTL)S.media[k]=MC[k]});
function wantMedia(eps){eps.forEach(function(e){var id=e.anilist_id,m=S.media[id];if(id&&(!m||(!m.f&&!(m.g&&m.g.length)))&&!MQ[id])MQ[id]=1});
 if(Object.keys(MQ).length&&!mTimer)mTimer=setTimeout(fetchMedia,120)}
function fetchMedia(){mTimer=null;var ids=Object.keys(MQ).slice(0,50).map(Number);if(!ids.length)return;
 var q="query($ids:[Int]){Page(perPage:50){media(id_in:$ids,type:ANIME){id bannerImage coverImage{extraLarge large color} genres averageScore}}}";
 fetch("https://graphql.anilist.co",{method:"POST",headers:{"Content-Type":"application/json",Accept:"application/json"},body:JSON.stringify({query:q,variables:{ids:ids}})})
 .then(function(r){if(!r.ok)throw new Error(r.status);return r.json()}).then(function(j){
  var got={};((j.data&&j.data.Page&&j.data.Page.media)||[]).forEach(function(m){
   var old=S.media[m.id]||{},v={f:1,c:old.c||(m.coverImage&&(m.coverImage.extraLarge||m.coverImage.large))||"",b:m.bannerImage||"",col:(m.coverImage&&m.coverImage.color)||"",g:(m.genres||[]).slice(0,4),s:m.averageScore||0,ts:Date.now()};
   S.media[m.id]=MC[m.id]=v;got[m.id]=1});
  ids.forEach(function(id){delete MQ[id];if(!got[id])S.media[id]=MC[id]=S.media[id]||{f:1,c:"",b:"",col:"",g:[],s:0,ts:Date.now()}});
  store("al1",MC);applyMedia();if(Object.keys(MQ).length)mTimer=setTimeout(fetchMedia,700)})
 .catch(function(){ids.forEach(function(id){delete MQ[id]})});
}
function applyMedia(){document.querySelectorAll("[data-al]:not(.has-img)").forEach(paintArt);document.querySelectorAll("[data-al].has-img").forEach(soft);
 if(S.sort==="score")render(true)}
// covers of shows tagged Ecchi stay blurred until hover/tap
function soft(el){var m=S.media[el.dataset.al];if(m&&m.g&&m.g.indexOf("Ecchi")>=0)el.classList.add("soft")}
function paintArt(el){var m=S.media[el.dataset.al];if(!m)return;soft(el);
 if(m.col)el.closest("[data-c]")&&el.closest("[data-c]").style.setProperty("--c",m.col);
 var src=el.dataset.kind==="banner"?(m.b||m.c):m.c;if(!src)return;
 var img=new Image();img.alt="";img.decoding="async";img.loading="lazy";img.referrerPolicy="no-referrer";
 img.onload=function(){el.classList.add("has-img","loaded")};img.onerror=function(){img.remove()};img.src=src;el.classList.add("has-img");el.appendChild(img)}
function art(e,cls,kind){var c=hash(String(e.anilist_id||e.title)),h1=c%360,h2=(h1+70)%360;
 var a=h("div",{class:"art "+(cls||""),"data-al":e.anilist_id||null,"data-kind":kind||null,style:"--h1:"+h1+";--h2:"+h2},h("span",{class:"art-ph",text:(e.title_en||e.title||"?").replace(/[^A-Za-z0-9\u0600-\u06FF]/g,"").slice(0,2).toUpperCase()}));
 if(e.anilist_id)setTimeout(function(){paintArt(a)},0);return a}

/* ---------- link pieces: databases & platforms ---------- */
var BRAND=[["crunchyroll","#f47521"],["youtube","#ff0033"],["netflix","#e50914"],["bilibili","#00a1d6"],["iqiyi","#00cc4c"],["iq","#00cc4c"],["prime","#00a8e1"],["amazon","#00a8e1"],["hidive","#00aeef"],["hulu","#1ce783"],["disney","#113ccf"],["tencent","#ff7a00"],["wetv","#ff7a00"],["tubi","#7408ff"],["youku","#2a8cff"],["crackle","#f6a800"],["oceanveil","#22c3c3"],["ani-one","#e60012"],["muse","#d4145a"],["shahid","#0bb8a9"],["spacetoon","#2e8bff"],["anghami","#a73cf2"]];
function brand(n){n=(n||"").toLowerCase().replace(/\s+/g,"");for(var i=0;i<BRAND.length;i++)if(n.indexOf(BRAND[i][0])>=0)return BRAND[i][1];return "#8b7bff"}
function sxe(s,ep){return (s!=null&&s!==""?"S"+p2(+s||0):"")+(ep!=null&&ep!==""?"E"+p2(+ep||0):"")}
// Each database uses its own numbering, so show it per button.
function nz(v){return v!=null&&v!==""}
function dbInfo(e){
 var D=e.dbs||{},out=[];
 // AniDB
 var a=e.anidb||{},aid=a.aid||e.anidb_id,aUrl=a.eid?"https://anidb.net/episode/"+a.eid:safeUrl(a.url),aLvl=a.eid||/\/episode\//.test(aUrl)?"ep":"series";
 if(!aUrl&&aid){aUrl="https://anidb.net/anime/"+aid;aLvl="series"}
 var aNum=nz(a.episode_no)?a.episode_no:(D.anidb&&nz(D.anidb.episode)?D.anidb.episode:null);
 out.push(aUrl?{k:"anidb",n:"AniDB",num:nz(aNum)?"ح "+aNum:"",url:aUrl,title:a.title||"",lvl:aLvl,low:a.match_confidence==="low"}:{k:"anidb",n:"AniDB",miss:true});
 // TVDB
 var t=e.tvdb||{},tUrl=safeUrl(t.url)||(t.episode_id?"https://thetvdb.com/dereferrer/episode/"+t.episode_id:""),tLvl="ep";
 var tS=nz(t.season)?t.season:t.predicted_season,tE=nz(t.episode)?t.episode:t.predicted_episode,tPred=!nz(t.episode)&&nz(t.predicted_episode);
 if(!tUrl&&(t.series_id||e.tvdb_id)){tUrl="https://thetvdb.com/dereferrer/series/"+(t.series_id||e.tvdb_id);tLvl="series"}
 out.push(tUrl?{k:"tvdb",n:"TVDB",num:sxe(tS,tE),pred:tPred,url:tUrl,title:t.title||"",lvl:tLvl,low:t.match_confidence==="low"}:{k:"tvdb",n:"TVDB",miss:true});
 // TMDB
 var m=e.tmdb||{},mS=nz(m.season)?m.season:m.predicted_season,mE=nz(m.episode)?m.episode:m.predicted_episode,mPred=!nz(m.episode)&&nz(m.predicted_episode);
 var tv=m.tv_id||e.tmdb_id,mUrl=safeUrl(m.url),mLvl="ep";
 if(!mUrl&&tv){mUrl="https://www.themoviedb.org/tv/"+tv;mLvl="series"}
 if(!mUrl&&m.movie_id){mUrl="https://www.themoviedb.org/movie/"+m.movie_id;mLvl="ep"}
 out.push(mUrl?{k:"tmdb",n:"TMDB",num:sxe(mS,mE),pred:mPred,url:mUrl,title:m.title||"",lvl:mLvl,low:m.match_confidence==="low"}:{k:"tmdb",n:"TMDB",miss:true});
 return out}
function dbRow(e,big){
 var w=h("div",{class:"dbs"+(big?" big":"")});
 dbInfo(e).forEach(function(d){
  if(d.miss){w.appendChild(h("span",{class:"db db-"+d.k+" miss",title:d.n+": لم تُطابق هذه الحلقة بعد"},h("span",{class:"db-top"},h("b",{text:d.n})),h("small",{text:"لم تُطابق بعد"})));return}
  var tip=d.n+(d.num?" "+d.num:"")+(d.title?" — "+d.title:"")+(d.lvl==="series"?" (صفحة العمل؛ رابط الحلقة لم يُطابق بعد)":" (صفحة الحلقة)")+(d.pred?" — ترقيم تقديري":"")+(d.low?" — مطابقة غير مؤكدة":"");
  var kids=[h("span",{class:"db-top"},h("b",{text:d.n}),h("i",{class:"arr",text:"↗"})),h("span",{class:"num",text:d.num||(d.lvl==="series"?"العمل":"الحلقة")}),
   d.lvl==="series"?h("small",{text:d.pred?"ترقيم تقديري · صفحة العمل":"صفحة العمل"}):h("small",{class:"ok",text:d.low?"صفحة الحلقة (غير مؤكدة)":"صفحة الحلقة"}),big&&d.title?h("em",{text:d.title}):null];
  w.appendChild(ext(d.url,"db db-"+d.k+(d.lvl==="series"?" lvl-series":"")+(d.low||d.pred?" low":""),kids,tip))});
 if(e.numbering_note)w.appendChild(h("span",{class:"nn",title:"ملاحظة الترقيم",text:"ℹ️ "+e.numbering_note}));
 return w}
function regionShort(r){if(!r||/^unknown/i.test(r))return"";var x=String(r).split(/[\s(]/)[0];return x.length<=6?x:""}
function platRow(e,big){
 var w=h("div",{class:"plats"+(big?" big":"")});
 if(!e.links.length){w.appendChild(h("span",{class:"plat miss",text:"لا توجد منصة رسمية معروفة بعد"}));return w}
 e.links.forEach(function(p){var c=brand(p.name);
  var tag=p.level==="series"?h("small",{text:"صفحة المسلسل"}):p.level==="home"?h("small",{class:"home",text:"الموقع"}):h("small",{class:"epl",text:"▶ الحلقة"});
  var rg=regionShort(p.region);
  var kids=[h("i",{class:"pdot"}),h("b",{text:p.name}),rg?h("span",{class:"rg",text:rg}):null,tag];
  var tip=p.name+(p.level==="episode"?" — صفحة الحلقة":p.level==="series"?" — صفحة المسلسل":" — الموقع الرسمي")+(p.region?" · المنطقة: "+p.region:"");
  w.appendChild(p.url?ext(p.url,"plat lvl-"+p.level,kids,tip):h("span",{class:"plat nolink",title:tip},kids));
  w.lastChild.style.setProperty("--pc",c)});
 return w}

/* ---------- status & countdown ---------- */
function status(el,t,now){var d=t-now,st;
 if(d<=0)st=now-t<JUST?"just":"aired";else st=d<DAY?"soon":"later";
 if(el.dataset.st!==st){el.dataset.st=st;el.className="pill st "+st;el.textContent="";
  if(st==="just"){el.appendChild(h("i",{class:"pulse"}));el.appendChild(h("b",{text:"NEW"}));el.appendChild(h("span",{class:"ago"}))}
  else if(st==="aired"){el.appendChild(h("span",{text:"✓ صدرت"}))}
  else if(st==="soon"){el.appendChild(h("span",{text:"⏳ "}));el.appendChild(h("span",{class:"cd"}))}
  else el.appendChild(h("span",{text:"🗓 قادمة"}))}
 if(st==="soon")el.lastChild.textContent=cd(d);
 if(st==="just")el.lastChild.textContent=" "+ago(now-t)}
function stEl(e,now){var s=h("span",{"data-role":"s","data-t":e.t});status(s,e.t,now);return s}
function digits(){var w=h("div",{class:"digits","data-role":"digits"});
 [["d","يوم"],["h","ساعة"],["m","دقيقة"],["s","ثانية"]].forEach(function(u){w.appendChild(h("div",{class:"unit u-"+u[0]},h("div",{class:"dg","data-u":u[0]},h("span",{class:"n",text:"00"})),h("small",{text:u[1]})))});return w}
function setDigits(w,ms){var x=cdParts(ms);w.classList.toggle("nodays",!x.d);
 ["d","h","m","s"].forEach(function(u){var box=w.querySelector('[data-u="'+u+'"]'),v=p2(x[u]),n=box.firstChild;
  if(n.textContent!==v){if(RM||!box.dataset.init){n.textContent=v;box.dataset.init=1;return}
   var nn=h("span",{class:"n in",text:v});n.classList.add("out");box.appendChild(nn);setTimeout(function(){n.remove()},420)}})}

/* ---------- cards ---------- */
function tagsFor(e,full){var t=[];
 t.push(h("span",{class:"tag ep",text:"الحلقة "+e.episode+(e.episode_total?" / "+e.episode_total:"")}));
 if(e.season)t.push(h("span",{class:"tag",text:e.season}));
 t.push(h("span",{class:"tag "+(e.is_new?"new":"rerun"),text:e.is_new?"✦ جديدة":"↻ إعادة"}));
 t.push(h("span",{class:"tag kind",text:KIND[e.medium]||KIND.other}));
 if(full&&e.format)t.push(h("span",{class:"tag",text:e.format.replace(/_/g," ")}));
 if(e.verification_level>=2)t.push(h("span",{class:"tag ok",title:"تم التحقق من مصدرين أو أكثر",text:"✔ موثّقة"}));
 return t}
function favBtn(e){var on=isFav(e.anilist_id);return h("button",{type:"button",class:"fav"+(on?" on":""),"data-fav":e.anilist_id,"aria-pressed":on,"aria-label":"أضف إلى مفضلتي",title:"مفضلتي"},h("span",{text:"♥"}))}
function card(e,now){
 var title=titleOf(e),alt=[];
 if(e.title_en&&e.title_en!==title)alt.push(e.title_en);if(e.title&&e.title!==title&&e.title!==e.title_en)alt.push(e.title);
 var c=clock(e.t);
 var poster=art(e,"poster");poster.appendChild(h("span",{class:"ep-badge"},h("small",{text:"ح"}),String(e.episode)));
 poster.setAttribute("data-open",e.id);poster.setAttribute("role","button");poster.setAttribute("tabindex","0");if(e.t<=now&&now-e.t<LIVEWIN)poster.appendChild(h("span",{class:"onair-b onair-poster","aria-label":"مباشر",text:"● مباشر"}));
 poster.setAttribute("aria-label","تفاصيل الحلقة "+e.episode+" من "+title);poster.setAttribute("aria-haspopup","dialog");
 var body=h("div",{class:"body"},
  h("div",{class:"row1"},h("span",{class:"time"},h("b",{text:c.hm}),h("small",{text:c.ap})),stEl(e,now)),
  h("h3",{class:"title"},e.anilist_id?h("a",{href:"#/series/"+e.anilist_id,class:"open",title:"كل حلقات "+title,text:title}):h("button",{type:"button",class:"open","data-open":e.id,text:title})),
  alt.length?h("p",{class:"alt",text:alt.join(" · ")}):null,
  h("div",{class:"tags"},tagsFor(e)));
 var links=h("div",{class:"links"},platRow(e),dbRow(e));
 var since=isSince(e,now);
 var a=h("article",{class:"card"+(S.first&&!RM?" rv":" in")+(e.t<=now&&now-e.t<JUST?" is-just":"")+(since?" since":""),"data-id":e.id,"data-c":"",tabindex:"-1"},
  h("i",{class:"shine","aria-hidden":"true"}),poster,body,links,
  h("div",{class:"card-acts"},since?h("span",{class:"since-b",title:"صدرت بعد آخر زيارة لك",text:"🆕 منذ زيارتك"}):null,
   shareBtn(function(){return pageUrl("#/ep/"+encodeURIComponent(e.id))},function(){return titleOf(e)+" — الحلقة "+e.episode+" | رسومي"},null,"card-share"),favBtn(e)));
 return a}
function miniCard(e,now){var c=clock(e.t);
 return h("button",{type:"button",class:"mini","data-open":e.id,"data-c":""},art(e,"mini-art"),
  h("span",{class:"mini-b"},h("b",{class:"mini-t",text:titleOf(e)}),h("span",{class:"mini-m",text:"الحلقة "+e.episode+" · "+c.hm+" "+c.ap}),stEl(e,now)))}

/* ---------- filtering & sorting ---------- */
function match(e){
 if((S.fav||(S.route&&S.route.v==="favs"))&&!isFav(e.anilist_id))return false;
 if(S.pl&&e.links.every(function(p){return p.name!==S.pl}))return false;
 if(S.kind&&kg(e)!==S.kind)return false;
 if(S.fresh==="new"&&!e.is_new)return false;if(S.fresh==="rerun"&&e.is_new)return false;
 return !S.q||e.hay.indexOf(S.q)>=0}
function sorter(){var s=S.sort;
 if(s==="time-desc")return function(a,b){return b.t-a.t};
 if(s==="title")return function(a,b){return titleOf(a).localeCompare(titleOf(b),"ar")};
 if(s==="score")return function(a,b){return((S.media[b.anilist_id]||{}).s||0)-((S.media[a.anilist_id]||{}).s||0)||a.t-b.t};
 return function(a,b){return a.t-b.t||titleOf(a).localeCompare(titleOf(b))}}

/* ---------- views ---------- */
function navState(){var v=S.route.v,n=v==="shows"||v==="series"?"shows":v==="week"?"week":v==="favs"?"favs":"home";
 document.querySelectorAll(".nav a,.bnav a").forEach(function(a){var on=a.dataset.nav===n;a.classList.toggle("on",on);if(on)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current")})}
function selDay(){var r=S.route;return r.v==="day"?r.d:today()}
function signature(){var n=0,j=0,now=Date.now();loaded().forEach(function(e){if(e.t<=now){n++;if(now-e.t<JUST)j++}});return n+"|"+j+"|"+today()}
var BASE_TITLE="رسومي — أحدث حلقات الأنمي بتوقيت الرياض";
function setDocTitle(name){var r=S.route||{v:"home"},t=BASE_TITLE;
 if(name)t=name+" — كل الحلقات والمواعيد | رسومي";
 else if(r.v==="shows")t="كل الأعمال — أرشيف الأنمي مرتّب | رسومي";
 else if(r.v==="week")t="الجدول الأسبوعي لحلقات الأنمي | رسومي";
 else if(r.v==="favs")t="المفضلة | رسومي";
 else if(r.v==="day"&&r.d){var l=dlabel(r.d,today());t="حلقات "+(l.rel||l.txt)+" | رسومي"}
 document.title=t}
var EM={
 filtered:{i:"🔍",t:"لا توجد حلقات مطابقة لبحثك أو التصفية.",b:"مسح البحث والتصفية"},
 none:{i:"🌙",t:"لا توجد حلقات في هذا اليوم.",b:""},
 nodata:{i:"📭",t:"لا توجد بيانات محفوظة لهذا اليوم.",b:""},
 shows:{i:"🔍",t:"لا توجد أعمال مطابقة.",b:""}};
function clearFilters(){S.q="";S.pl="";S.kind="";S.fresh="";S.fav=false;$("q").value="";$("platform").value="";$("favs").classList.remove("on");$("favs").setAttribute("aria-pressed","false");
 document.querySelectorAll(".seg button").forEach(function(b){b.classList.toggle("on",b.dataset.v==="")});SH.q="";render(true)}
function emState(k){var em=$("empty"),x=EM[k]||EM.none;em.hidden=false;em.textContent="";
 em.appendChild(h("span",{class:"empty-ico","aria-hidden":"true",text:x.i}));em.appendChild(h("p",{text:x.t}));
 if(x.b){var b=h("button",{type:"button",class:"btn-ghost",text:x.b});b.onclick=clearFilters;em.appendChild(b)}}
function render(soft){
 var r=S.route,now=Date.now(),nk=today(),root=$("view"),y=window.scrollY;
 S.sig=signature();if(soft)S.first=false;
 placeTools(false);root.textContent="";$("older").hidden=true;$("older").disabled=false;
 document.body.dataset.view=r.v;setDocTitle();
 renderStats(now,nk);if(r.v==="home"||r.v==="day")renderShowcase(now,nk);renderTabs(nk);navState();
 if(r.v==="series"){renderSeries(r.id,root,now)}
 else if(r.v==="shows"){renderShows(root,now)}
 else if(r.v==="week"){renderWeek(root,now,nk)}
 else{
  var favOnly=r.v==="favs",multi=!!(S.q||S.fav||favOnly),eps;
  if(multi){eps=loaded().filter(match).sort(sorter());
   var by={};eps.forEach(function(e){var k=dkey(e.t);(by[k]=by[k]||[]).push(e)});
   Object.keys(by).sort().reverse().forEach(function(k){var l=dlabel(k,nk);
    root.appendChild(h("h2",{class:"day-h"},h("a",{href:"#/day/"+k,text:l.rel||l.wd}),h("small",{text:l.txt})));
    var g=h("div",{class:"cards"});by[k].forEach(function(e){g.appendChild(card(e,now))});root.appendChild(g)});
   var miss=allDays().filter(function(d){return !S.days[d]}).length;
   if(miss){var b=h("button",{type:"button",class:"btn-ghost",text:"🔎 ابحث في كل الأيام المحفوظة ("+miss+" يوم غير محمّل)"});b.onclick=function(){b.disabled=true;Promise.all(allDays().map(function(d){return loadDay(d)})).then(function(){render(true)})};root.appendChild(h("div",{class:"more"},b))}
   $("count").textContent=eps.length+" حلقة مطابقة في "+Object.keys(S.days).length+" يوم محمّل"+(S.fav||favOnly?" · مفضلتي":"");
   if(favOnly&&!Object.keys(FAV).length){root.textContent="";root.appendChild(h("div",{class:"glass pad state"},h("span",{class:"empty-ico","aria-hidden":"true",text:"♡"}),h("h2",{text:"مفضلتك فارغة"}),h("p",{class:"muted",text:"اضغط ♥ على أي حلقة أو عمل لإضافته هنا، وتابعه بسهولة في كل زيارة."}),h("a",{href:"#/shows",class:"btn-grad",text:"📚 تصفّح الأعمال"})));$("count").textContent="";$("empty").hidden=true}
   else if(favOnly&&!eps.length){root.appendChild(h("div",{class:"glass pad state"},h("span",{class:"empty-ico","aria-hidden":"true",text:"♡"}),h("h2",{text:"لا توجد حلقات لأعمالك المفضلة في الأيام المحفوظة"}),h("a",{href:"#/shows",class:"btn-ghost",text:"📚 تصفّح الأعمال"})));$("empty").hidden=true}
   if(eps.length||favOnly)$("empty").hidden=true;else emState(S.q||S.pl||S.kind||S.fresh||S.fav?"filtered":"none");
   if(favOnly)placeTools(true);
  }else{
   var d=selDay(),all=localEps(d);eps=all.filter(match).sort(sorter());
   var l=dlabel(d,nk);
   root.appendChild(h("div",{class:"day-head"},h("h2",null,h("span",{class:"rel",text:l.rel||l.wd}),h("small",{text:l.txt})),
    h("span",{class:"day-n",text:(localCount(d)||0)+" حلقة"})));
   if(S.sort==="time"||S.sort==="time-desc")timeline(root,eps,now,d===nk);
   else{var g=h("div",{class:"cards"});eps.forEach(function(e){g.appendChild(card(e,now))});root.appendChild(g)}
   $("count").textContent=eps.length===all.length?"":eps.length+" من "+all.length+" حلقة بعد التصفية";
   $("empty").hidden=!!eps.length;
   if(eps.length)$("empty").hidden=true;
   else if(!rFilesFor(d).some(dayInfo))emState("nodata");
   else emState(S.q||S.pl||S.kind||S.fresh?"filtered":"none");
   var od=olderDay();$("older").hidden=!(od&&d===nk);
  }
 }
 $("date").value=r.v==="day"?r.d:"";
 if(soft)window.scrollTo(0,y);
 reveal();S.first=false;$("view").removeAttribute("aria-busy")}
function timeline(root,eps,now,isToday){
 var g=h("div",{class:"cards"}),nowPut=false,desc=S.sort==="time-desc";
 eps.forEach(function(e){var past=e.t<=now;
  if(isToday&&!nowPut&&(desc?past:!past)){nowPut=true;g.appendChild(nowLine())}
  g.appendChild(card(e,now))});
 if(isToday&&!nowPut&&eps.length)g.appendChild(nowLine());
 root.appendChild(g)}
function nowLine(){var c=clock(Date.now());return h("div",{class:"now-line"},h("span",{text:"الآن · "},h("b",{"data-role":"nowclock",text:c.hm+" "+c.ap})))}
function renderStats(now,nk){var t=localEps(nk),a=0,j=0;t.forEach(function(e){if(e.t<=now){a++;if(now-e.t<JUST)j++}});
 var st=$("stats");st.textContent="";
 [["🎞",t.length,"حلقة اليوم"],["✓",a,"صدرت"],["⏳",t.length-a,"قادمة اليوم"],["🔥",j,"صدرت للتو"]].forEach(function(x,i){
  st.appendChild(h("div",{class:"stat s"+i},h("span",{class:"si",text:x[0]}),h("b",{text:String(x[1])}),h("small",{text:x[2]})))})}
function nextUp(now){var c=loaded().filter(function(e){return e.t>now}).sort(function(a,b){return a.t-b.t});if(!c.length)return null;
 return{e:c[0],same:c.filter(function(x){return x.t===c[0].t}),rest:c.slice(1,5)}}
function renderShowcase(now,nk){
 var sc=$("showcase"),nx=nextUp(now),key=(nx?nx.e.id+nx.same.length+nx.rest.map(function(x){return x.id}).join():"none")+"|"+S.sig+"|"+TZ;
 if(sc.dataset.key===key)return;sc.dataset.key=key;sc.textContent="";
 var sp;
 if(nx){var e=nx.e,c=clock(e.t),l=dlabel(dkey(e.t),nk);
  var bg=art(e,"spot-bg","banner"),soon=e.t-now<HOUR;
  sp=h("div",{class:"spot"+(soon?" spot-soon":""),"data-c":""},bg,h("i",{class:"speedlines","aria-hidden":"true"}),h("div",{class:"spot-in"},
   art(e,"spot-poster"),
   h("div",{class:"spot-txt"},
    h("span",{class:"eyebrow"+(soon?" hot":"")},h("i",{class:"dot"}),soon?"الحلقة القادمة · بعد أقل من ساعة":"الحلقة القادمة"),
    h("h2",{class:"spot-t"},h("button",{type:"button",class:"open","data-open":e.id,text:titleOf(e)})),
    h("p",{class:"spot-m",text:"الحلقة "+e.episode+(e.episode_total?" من "+e.episode_total:"")+" · "+(l.rel||l.wd)+" "+c.hm+" "+c.ap+" بتوقيت "+tzLabel()}),
    nx.same.length>1?h("p",{class:"spot-more",text:"+ "+(nx.same.length-1)+" حلقات أخرى في نفس الموعد"}):null,
    digits(),
    nx.rest.length?h("div",{class:"after"},h("small",{text:"بعدها:"}),nx.rest.map(function(x){var k=clock(x.t);return h("button",{type:"button","data-open":x.id,title:titleOf(x)},h("b",{text:k.hm+" "+k.ap}),titleOf(x))})):null)));
  sp.querySelector(".digits").dataset.t=e.t;
 }else sp=h("div",{class:"spot empty-spot"},h("div",{class:"spot-in"},h("div",{class:"spot-txt"},h("span",{class:"eyebrow",text:"الحلقة القادمة"}),h("h2",{class:"spot-t",text:"لا حلقات قادمة في الأيام المحمّلة"}),h("p",{class:"spot-m",text:"تابع الأيام التالية من الشريط بالأسفل."}))));
 var live=loaded().filter(function(e){return e.t<=now&&now-e.t<LIVEWIN}).sort(function(a,b){return b.t-a.t});
 var lt="يُعرض الآن / عُرض للتو";
 if(!live.length){live=loaded().filter(function(e){return e.t<=now}).sort(function(a,b){return b.t-a.t}).slice(0,6);lt="آخر ما صدر"}
 var lw=h("div",{class:"live"},h("div",{class:"live-h"},h("h2",null,h("i",{class:"rec"}),lt,lt.indexOf("الآن")>=0?h("span",{class:"onair-b",text:"ON AIR"}):null),h("small",{text:live.length+" حلقة"})),h("div",{class:"live-list"},live.slice(0,8).map(function(e){return miniCard(e,now)})));
 if(!live.length)lw.lastChild.appendChild(h("p",{class:"muted",text:"لم تصدر حلقات بعد في الأيام المحمّلة."}));
 sc.appendChild(sp);sc.appendChild(lw);
 var dg=sc.querySelector(".digits");if(dg)setDigits(dg,+dg.dataset.t-now)}
function renderTabs(nk){
 var tb=$("tabs"),sel=S.route.v==="series"||S.route.v==="shows"?"":selDay(),lo=addDays(nk,-6),set={};
 allDays().forEach(function(d){var a=dkey(wallToUtc(d,TZR)),b=dkey(wallToUtc(addDays(d,1),TZR)-1e3);set[a]=1;set[b]=1});
 set[nk]=1;var ds=Object.keys(set).filter(function(d){return d>=lo}).sort();
 var key=ds.join()+sel+nk+TZ+Object.keys(S.days).sort().join()+JSON.stringify(S.idx.days.map(function(x){return x.n}));if(tb.dataset.key===key)return;tb.dataset.key=key;tb.textContent="";
 ds.forEach(function(d){var l=dlabel(d,nk),inf=dayInfo(d),on=d===sel;
  var n=localCount(d);tb.appendChild(h("a",{href:d===nk?"#/":"#/day/"+d,class:"tab"+(on?" on":"")+(d===nk?" today":"")+(d<nk?" past":""),role:"tab","aria-selected":on},
   h("small",{text:l.rel||l.wd}),h("b",{text:l.dm}),h("span",{class:"tn",text:n==null?"":n+" حلقة"})))});
 var on=tb.querySelector(".on");if(on)requestAnimationFrame(function(){var r=on.getBoundingClientRect(),p=tb.getBoundingClientRect();if(r.left<p.left||r.right>p.right)tb.scrollLeft+=r.left-p.left-(p.width-r.width)/2})}
function olderDay(){var lo=Object.keys(S.days).sort()[0];if(!lo)return null;var c=allDays().filter(function(d){return !S.days[d]&&d<lo}).reverse()[0];if(!c)return null;var k=dkey(wallToUtc(addDays(c,1),TZR)-1e3);return k<today()?k:addDays(today(),-1)}
function genreTags(e){var m=S.media[e.anilist_id];if(!m||!m.g)return null;return m.g.map(function(g){return h("span",{class:"tag genre",text:g})})}

/* ---------- series archive (data/series/*.json, falls back to aggregating day files) ---------- */
var SER={idx:null,idxP:null,files:{},filesP:{},extra:{}};
function norm(s){return String(s==null?"":s).toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"")
 .replace(/[\u064B-\u065F\u0670\u0640]/g,"").replace(/[أإآٱ]/g,"ا").replace(/ى/g,"ي").replace(/ة/g,"ه").replace(/ؤ/g,"و").replace(/ئ/g,"ي")
 .replace(/[^a-z0-9\u0600-\u06FF]+/g," ").trim()}
function lev(a,b){if(Math.abs(a.length-b.length)>1)return 9;var p=[],i,j;for(j=0;j<=b.length;j++)p[j]=j;
 for(i=1;i<=a.length;i++){var c=[i];for(j=1;j<=b.length;j++)c[j]=Math.min(p[j]+1,c[j-1]+1,p[j-1]+(a[i-1]===b[j-1]?0:1));p=c}return p[b.length]}
function subseq(t,w){var j=0,st=-1;for(var x=0;x<w.length&&j<t.length;x++)if(w[x]===t[j]){if(st<0)st=x;j++;if(j===t.length)return x-st+1<=Math.ceil(t.length*1.5)}return false}
// token match: substring (best) > typo within 1 edit > compact subsequence inside one word
function fuzzy(q,hay){if(!q)return 1;var toks=q.split(" "),words=hay.split(" "),sc=0;
 for(var i=0;i<toks.length;i++){var t=toks[i];if(!t)continue;var k=hay.indexOf(t);
  if(k>=0){sc+=k===0||hay[k-1]===" "?3:2;continue}
  var ok=false;if(t.length>=4)for(var w=0;w<words.length&&!ok;w++){if(lev(t,words[w])<=1||(t.length>=4&&subseq(t,words[w])))ok=true}
  if(ok){sc+=1;continue}return 0}
 return sc}
function loadSeriesIndex(){if(SER.idxP)return SER.idxP;
 return SER.idxP=getJSON("data/series/index.json?v="+Math.floor(Date.now()/6e4)).then(function(j){
  var a=Array.isArray(j)?j:(j&&(j.series||j.items||j.shows))||[];SER.idx=a.filter(function(x){return x&&x.anilist_id!=null&&!(/^\d+\s*[-–—]\s*\d+$/.test(String(x.latest_aired_episode==null?"":x.latest_aired_episode).trim())&&(x.episodes_known||x.episode_count||1)<=1)});
  SER.idx.forEach(function(x){seedMedia(x.anilist_id,{cover_url:x.cover_url,banner_url:x.banner_url})});return SER.idx})
 .catch(function(){SER.idx=null;setTimeout(function(){SER.idxP=null},6e4);return null})}
function seedMedia(id,si){if(!id||!si)return;var c=si.cover_url||si.cover||"",b=si.banner_url||"";if(!c&&!b)return;
 var m=S.media[id];if(m&&m.c)return;S.media[id]={c:safeUrl(c),b:safeUrl(b),col:m&&m.col||"",g:si.genres||m&&m.g||[],s:si.score_anilist||m&&m.s||0,ts:Date.now()}}
function loadAllDays(){return Promise.all(allDays().map(function(d){return loadDay(d)}))}
function loadSeriesFile(id){if(SER.files[id])return Promise.resolve(SER.files[id]);if(SER.filesP[id])return SER.filesP[id];
 return SER.filesP[id]=getJSON("data/series/"+encodeURIComponent(id)+".json?v="+Math.floor(Date.now()/6e4)).then(function(j){SER.files[id]=j;delete SER.filesP[id];return j})
 .catch(function(){delete SER.filesP[id];return null})}
// one list of every known show: series index first, then whatever the loaded day files add
function showsList(){var now=Date.now(),by={};
 (SER.idx||[]).forEach(function(x){var id=String(x.anilist_id);by[id]={id:id,title:x.title||"",title_en:x.title_en||"",title_ar:x.title_ar||"",cover:x.cover_url||"",total:x.episode_total||null,
  latest:x.latest_aired_episode!=null?x.latest_aired_episode:null,latestT:null,nextEp:x.next_episode!=null?x.next_episode:null,nextT:x.next_air_time_utc?Date.parse(x.next_air_time_utc):null,status:x.status||"",n:x.episodes_known||x.episode_count||0,eps:{}}});
 loaded().forEach(function(e){var id=String(e.anilist_id);if(!e.anilist_id)return;var s=by[id]||(by[id]={id:id,title:e.title,title_en:e.title_en||"",title_ar:e.title_ar||"",cover:"",total:null,latest:null,latestT:null,nextEp:null,nextT:null,status:"",n:0,eps:{}});
  if(!s.title)s.title=e.title;if(!s.title_en&&e.title_en)s.title_en=e.title_en;if(!s.title_ar&&(e.title_ar||e.series_info&&e.series_info.title_ar))s.title_ar=e.title_ar||e.series_info.title_ar;
  if(!s.total&&(e.episode_total||e.series_info&&e.series_info.episode_total))s.total=e.episode_total||e.series_info.episode_total;
  if(!s.status&&e.series_info&&e.series_info.status)s.status=e.series_info.status;s.season=s.season||e.season;s.medium=s.medium||e.medium;
  s.eps[e.episode]=1;
  if(e.t<=now){if(s.latestT==null||e.t>s.latestT){s.latestT=e.t;if(s.latest==null||+e.episode>+s.latest)s.latest=e.episode}}
  else if(s.nextT==null||e.t<s.nextT||s.nextT<=now){s.nextT=e.t;s.nextEp=e.episode}});
 return Object.keys(by).map(function(k){var s=by[k];s.n=Math.max(s.n||0,Object.keys(s.eps).length);if(s.nextT!=null&&s.nextT<=now){s.nextT=null}
  s.name=s.title_ar||s.title_en||s.title;s.hay=norm([s.title,s.title_en,s.title_ar].join(" "));
  s.st=s.nextT?"airing":/FINISHED/.test(s.status)?"done":/NOT_YET/.test(s.status)?"soon":s.latest!=null?"airing":"soon";return s})}
var SH={q:"",st:"",sort:"latest",desc:true};
var STL={airing:"يُعرض الآن",done:"مكتمل",soon:"لم يبدأ بعد"};
function showTile(s,now){var fake={anilist_id:+s.id||s.id,title:s.title,title_en:s.title_en};
 var a=art(fake,"tile-art");a.appendChild(h("span",{class:"tile-st st-"+s.st,text:STL[s.st]}));
 var meta=[];if(s.latest!=null)meta.push("آخر حلقة: "+s.latest+(s.total?" / "+s.total:""));else if(s.total)meta.push(s.total+" حلقة");
 var nx=null;if(s.nextT){var c=clock(s.nextT);nx=h("span",{class:"tile-next"},"⏳ ح"+(s.nextEp!=null?s.nextEp:"")+" · ",h("span",{"data-role":"s","data-t":s.nextT,class:"pill st"}))}
 var t=h("a",{href:"#/series/"+s.id,class:"tile rv"+(S.first&&!RM?"":" in"),"data-c":""},a,h("span",{class:"tile-b"},h("b",{class:"tile-t",text:s.name}),
  s.title_en&&s.title_en!==s.name?h("small",{class:"tile-en",text:s.title_en}):s.title&&s.title!==s.name?h("small",{class:"tile-en",text:s.title}):null,
  h("small",{class:"tile-m",text:meta.join(" · ")+(s.n?" · "+s.n+" حلقة مؤرشفة":"")}),nx));
 if(s.cover)seedMedia(s.id,{cover_url:s.cover});
 var st=t.querySelector('[data-role="s"]');if(st)status(st,s.nextT,now);return t}
function renderShows(root,now){
 var list=showsList(),q=norm(SH.q);
 var head=h("div",{class:"shows-head"},h("div",null,h("h2",{class:"sh-title",text:"📚 أرشيف الأعمال"}),h("p",{class:"muted",text:"ابحث بالاسم العربي أو الإنجليزي أو الروماجي، واضغط على أي عمل لعرض كل حلقاته ومواعيدها."})));
 var inp=h("input",{id:"sq",type:"search",placeholder:"ابحث عن عمل… (مثال: maomao أو أفاتار)",autocomplete:"off",value:SH.q});
 var seg=h("div",{class:"seg"},[["","الكل"],["airing","يُعرض"],["soon","قادم"],["done","مكتمل"]].map(function(x){return h("button",{type:"button","data-v":x[0],class:SH.st===x[0]?"on":null,text:x[1]})}));
 var sel=h("select",{id:"ssort","aria-label":"ترتيب الأعمال"},[["latest","⇅ آخر حلقة صدرت"],["next","⇅ أقرب حلقة قادمة"],["alpha","⇅ أبجديًا"],["count","⇅ عدد الحلقات"]].map(function(x){return h("option",{value:x[0],selected:SH.sort===x[0]?"":null,text:x[1]})}));
 root.appendChild(head);root.appendChild(h("div",{class:"tools shows-tools"},h("div",{class:"search"},h("span",{"aria-hidden":"true",text:"⌕"}),inp),h("div",{class:"filters"},seg,sel)));
 var grid=h("div",{class:"tiles"});root.appendChild(grid);
 function fill(){var q=norm(SH.q),now=Date.now();grid.textContent="";
  var r=list.map(function(s){return{s:s,sc:fuzzy(q,s.hay)}}).filter(function(x){return x.sc>0&&(!SH.st||x.s.st===SH.st)});
  var cmp={alpha:function(a,b){return a.s.name.localeCompare(b.s.name,"ar")},
   latest:function(a,b){return(b.s.latestT||0)-(a.s.latestT||0)||a.s.name.localeCompare(b.s.name)},
   next:function(a,b){return(a.s.nextT||9e15)-(b.s.nextT||9e15)},
   count:function(a,b){return(+b.s.total||b.s.n)-(+a.s.total||a.s.n)}}[SH.sort];
  r.sort(function(a,b){return q?(b.sc-a.sc)||cmp(a,b):cmp(a,b)});
  r.forEach(function(x){grid.appendChild(showTile(x.s,now))});
  $("count").textContent=r.length+" عمل"+(q?" مطابق":"")+(SER.idx?"":" (من الأيام المحمّلة)");if(r.length)$("empty").hidden=true;else emState("shows");reveal()}
 var T;inp.addEventListener("input",function(){var v=this.value;clearTimeout(T);T=setTimeout(function(){SH.q=v;fill()},100)});
 seg.addEventListener("click",function(ev){var b=ev.target.closest("button");if(!b)return;SH.st=b.dataset.v;seg.querySelectorAll("button").forEach(function(x){x.classList.toggle("on",x===b)});fill()});
 sel.addEventListener("change",function(){SH.sort=this.value;fill()});
 fill();if(!S.first&&document.activeElement===document.body&&SH.q)inp.focus()}
// merge an episode list for one show: series file first, enriched by any day-file copy of the same episode
function seriesEpisodes(id){var map={},sf=SER.files[id],si=null;
 if(sf){si=sf.series_info||sf.info||null;(sf.episodes||[]).forEach(function(x){if(!x||x.episode==null||isMarathon(x)||/^\d+\s*[-–—]\s*\d+$/.test(String(x.episode).trim()))return;var e={};for(var k in x)e[k]=x[k];
  e.ep_title=x.title||x.title_en||null;e.title=null;e.anilist_id=id;if(si){e.series_info=e.series_info||si;if(!e.title_ar&&si.title_ar)e.title_ar=si.title_ar;if(!e.title_en&&si.title_en)e.title_en=si.title_en}e.id=x.id||"al"+id+"-e"+x.episode;map[String(x.episode)]=e})}
 loaded().forEach(function(d){if(String(d.anilist_id)!==String(id))return;var k=String(d.episode),e=map[k];
  if(!e){map[k]=d;return}for(var f in d)if(f!=="hay"&&f!=="links"&&f!=="t"&&(e[f]==null||(Array.isArray(e[f])&&!e[f].length)))e[f]=d[f];e.id=d.id;map[k]=e});
 var out=Object.keys(map).map(function(k){var e=map[k];if(!e.hay){if(!e.title&&si)e.title=si.title||si.title_romaji;e.air_time_utc=e.air_time_utc||null;prep(e)}return e})
  .filter(function(e){return true}).sort(function(a,b){return(+a.episode)-(+b.episode)||(a.t||0)-(b.t||0)});
 out.forEach(function(e){SER.extra[e.id]=e});return{eps:out,si:si}}
function epTitle(e){var i=e.episode_info||{};return i.title_ar||i.title_en||e.ep_title||i.title_ja||""}
function epRow(e,now,isNext){var has=!isNaN(e.t),c=has?clock(e.t):null,l=has?dlabel(dkey(e.t),today()):null,et=epTitle(e);
 return h("li",{class:"ep-row"+(has&&e.t<=now?" past":"")+(isNext?" is-next":""),"data-id":e.id},
  h("div",{class:"ep-no"},h("small",{text:"الحلقة"}),h("b",{text:String(e.episode)})),
  h("div",{class:"ep-main"},
   h("div",{class:"ep-top"},h("button",{type:"button",class:"open ep-t","data-open":e.id,text:et||"الحلقة "+e.episode+(e.episode_total?" من "+e.episode_total:"")}),has?stEl(e,now):h("span",{class:"pill st later",text:"الموعد غير معروف"})),
   has?h("p",{class:"ep-when",text:l.txt+" · "+c.hm+" "+c.ap+" ("+tzLabel()+")"}):null,
   (e.links.length||dbInfo(e).some(function(d){return !d.miss}))?h("div",{class:"links"},platRow(e),dbRow(e)):h("p",{class:"muted small ep-nolinks",text:"روابط المنصات وقواعد البيانات لهذه الحلقة لم تُطابق بعد."})))}
function renderSeries(id,root,now){
 var r=seriesEpisodes(id),eps=r.eps;$("empty").hidden=true;
 root.appendChild(h("a",{href:"#/shows",class:"back",text:"→ كل الأعمال"}));
 if(!eps.length){$("empty").hidden=true;root.appendChild(h("div",{class:"glass pad state"},h("span",{class:"empty-ico",text:"📭"}),h("h2",{text:"لا توجد حلقات محفوظة لهذا العمل"}),h("p",{class:"muted",text:"قد يكون العمل جديدًا ولم تُضف حلقاته إلى الأرشيف بعد."}),h("a",{href:"#/shows",class:"btn-ghost",text:"📚 تصفّح كل الأعمال"})));return}
 var e=eps[eps.length-1],si=r.si||e.series_info||{};for(var i=eps.length-1;i>=0;i--)if(eps[i].series_info){si=r.si||eps[i].series_info;e=eps[i];break}
 seedMedia(id,si);var title=si.title_ar||titleOf(e),alt=[si.title_en||e.title_en,si.title||e.title].filter(function(x,i,a){return x&&x!==title&&a.indexOf(x)===i});
 var syn=si.synopsis_ar||si.synopsis_en||"",facts=[];
 if(si.studios&&si.studios.length)facts.push(["🎬 الاستوديو",si.studios.join("، ")]);
 if(si.score_anilist)facts.push(["⭐ التقييم",si.score_anilist+"/100"]);
 if(si.status)facts.push(["📡 الحالة",{RELEASING:"يُعرض الآن",FINISHED:"مكتمل",NOT_YET_RELEASED:"لم يبدأ",HIATUS:"متوقف مؤقتًا",CANCELLED:"ملغى"}[si.status]||si.status]);
 if(si.year||si.season)facts.push(["📅 الموسم",[{WINTER:"شتاء",SPRING:"ربيع",SUMMER:"صيف",FALL:"خريف"}[si.season]||si.season,si.year].filter(Boolean).join(" ")]);
 var total=si.episode_total||e.episode_total;facts.push(["🎞 الحلقات",(total?total+" حلقة · ":"")+eps.length+" في الأرشيف"]);
 if(si.format||e.format)facts.push(["📺 النوع",String(si.format||e.format).replace(/_/g," ")]);
 var genres=(si.genres||[]).map(function(g){return h("span",{class:"tag genre",text:g})});
 var synP=syn?h("p",{class:"syn"+(syn.length>320?" clamp":""),text:syn.replace(/<[^>]+>/g,"")}):null;
 var more=syn.length>320?h("button",{type:"button",class:"btn-ghost small-btn",text:"اقرأ المزيد"}):null;
 if(more)more.onclick=function(){synP.classList.toggle("clamp");more.textContent=synP.classList.contains("clamp")?"اقرأ المزيد":"عرض أقل"};
 setDocTitle(title);
 root.appendChild(h("div",{class:"anime-head","data-c":""},art(e,"ah-bg","banner"),h("div",{class:"ah-in"},art(e,"ah-poster"),
  h("div",{class:"ah-txt"},h("h2",{text:title}),alt.length?h("p",{class:"alt",text:alt.join(" · ")}):null,
   h("div",{class:"tags"},genres),h("div",{class:"card-acts"},shareBtn(function(){return pageUrl("#/series/"+encodeURIComponent(id))},function(){return title+" — كل الحلقات والمواعيد | رسومي"},"مشاركة"),favBtn(e))))));
 root.appendChild(h("div",{class:"series-info"},h("dl",{class:"facts"},facts.map(function(f){return h("div",null,h("dt",{text:f[0]}),h("dd",{text:f[1]}))})),
  synP?h("div",{class:"syn-box"},h("h3",{text:si.synopsis_ar?"القصة":"القصة (بالإنجليزية)"}),synP,more):null,
  h("div",{class:"m-foot"},ext("https://anilist.co/anime/"+id,"btn-ghost","AniList ↗"),e.mal_id?ext("https://myanimelist.net/anime/"+e.mal_id,"btn-ghost","MyAnimeList ↗"):null)));
 var nextE=null;eps.forEach(function(x){if(x.t>now&&(!nextE||x.t<nextE.t))nextE=x});
 var desc=!!SH.desc,order=desc?eps.slice().reverse():eps;
 var tg=h("button",{type:"button",class:"btn-ghost small-btn",text:desc?"⇅ الأقدم أولًا":"⇅ الأحدث أولًا"});tg.onclick=function(){SH.desc=!SH.desc;render(true)};
 root.appendChild(h("div",{class:"day-head"},h("h2",null,h("span",{class:"rel",text:"كل الحلقات"}),h("small",{text:eps.length+" حلقة مؤرشفة"})),tg));
 if(desc){ // next episode first, then everything already aired (newest first); later scheduled ones folded away
  var later=eps.filter(function(x){return x.t>now&&x!==nextE}),rest=order.filter(function(x){return later.indexOf(x)<0&&x!==nextE});
  if(later.length)root.appendChild(h("details",{class:"later"},h("summary",{text:"🗓 حلقات مجدولة لاحقًا ("+later.length+")"}),h("ol",{class:"ep-list"},later.map(function(x){return epRow(x,now,false)}))));
  root.appendChild(h("ol",{class:"ep-list"},(nextE?[nextE]:[]).concat(rest).map(function(x){return epRow(x,now,x===nextE)})));
 }else root.appendChild(h("ol",{class:"ep-list"},order.map(function(x){return epRow(x,now,x===nextE)})));
 root.appendChild(storyBox(e));
 $("count").textContent="";
}

/* ---------- weekly schedule (#/week): one column per local day, compact episode chips ---------- */
function weekDays(nk){var set={},lo=addDays(nk,-1);allDays().forEach(function(d){set[dkey(wallToUtc(d,TZR))]=1;set[dkey(wallToUtc(addDays(d,1),TZR)-1e3)]=1});
 set[nk]=1;return Object.keys(set).filter(function(d){return d>=lo}).sort()}
function wchip(e,now){var c=clock(e.t),title=titleOf(e),past=e.t<=now;
 var a=art(e,"wchip-art");
 var el=h("a",{href:e.anilist_id?"#/series/"+e.anilist_id:"#/ep/"+encodeURIComponent(e.id),class:"wchip"+(past?" past":"")+(e.t<=now&&now-e.t<LIVEWIN?" onair":""),"data-c":"",title:title+" — الحلقة "+e.episode},
  a,h("span",{class:"wchip-b"},h("span",{class:"wchip-time"},h("b",{text:c.hm})," ",h("small",{text:c.ap})),
   h("b",{class:"wchip-t",text:title}),h("span",{class:"wchip-m",text:"الحلقة "+e.episode+(e.episode_total?" / "+e.episode_total:"")}),
   e.t<=now&&now-e.t<LIVEWIN?h("span",{class:"onair-b",text:"● مباشر"}):null));
 return el}
function renderWeek(root,now,nk){
 var ds=weekDays(nk),grid=h("div",{class:"week"}),total=0;
 root.appendChild(h("div",{class:"day-head"},h("h2",null,h("span",{class:"rel",text:"🗓️ الجدول الأسبوعي"}),h("small",{text:"كل يوم وحلقة — اضغط على أي حلقة لفتح صفحة العمل بكل حلقاته"})),
  h("a",{href:"#/",class:"btn-ghost small-btn",text:"☀️ عرض اليوم"})));
 ds.forEach(function(k){var l=dlabel(k,nk),eps=localEps(k).filter(match).sort(function(a,b){return a.t-b.t});total+=eps.length;
  var n=localCount(k);
  var col=h("section",{class:"wday"+(k===nk?" today":"")+(k<nk?" past":""),"aria-label":l.txt},
   h("a",{href:k===nk?"#/":"#/day/"+k,class:"wday-h"},h("b",{text:l.rel||l.wd}),h("small",{text:l.dm}),h("span",{class:"wday-n",text:(n==null?eps.length:n)+" حلقة"})));
  var list=h("div",{class:"wday-list"});
  if(!eps.length)list.appendChild(h("p",{class:"muted small wday-empty",text:n?"لا حلقات مطابقة":"—"}));
  eps.forEach(function(e){list.appendChild(wchip(e,now))});
  col.appendChild(list);grid.appendChild(col)});
 root.appendChild(grid);$("count").textContent="";$("empty").hidden=true;$("older").hidden=true;placeTools(true)}
// week/favs: move the search+filters tools row below the page header (it lives before #view in the DOM)
function placeTools(below){var t=document.querySelector("main.wrap>.tools")||($("view").querySelector(":scope>.tools"));if(!t)return;
 if(below){var hd=$("view").querySelector(":scope>.day-head,:scope>.state");if(hd)hd.after(t);else $("view").prepend(t)}
 else if(t.parentNode!==$("view").parentNode||t.nextElementSibling!==$("count")){$("count").before(t)}}
/* ---------- story / watch order ---------- */
function storyBox(e){var s=e.story,w=h("section",{class:"story"},h("h3",{text:"📖 ترتيب المشاهدة والتسلسل القصصي"}));
 if(!s.before.length&&!s.after.length&&!s.side.length){w.appendChild(h("p",{class:"muted",text:"لا توجد معلومات تسلسل قصصي لهذا العمل حاليًا."}));return w}
 var ol=h("ol",{class:"steps"}),n=0;
 s.before.forEach(function(x){ol.appendChild(h("li",{class:"step"},h("span",{class:"sn",text:String(++n)}),h("span",{text:x})))});
 ol.appendChild(h("li",{class:"step cur"},h("span",{class:"sn",text:String(++n)}),h("span",null,h("b",{text:(e.title_en||e.title)}),h("em",{text:" ◀ أنت هنا — الحلقة "+e.episode}))));
 s.after.forEach(function(x){ol.appendChild(h("li",{class:"step"},h("span",{class:"sn",text:String(++n)}),h("span",{text:x})))});
 w.appendChild(ol);
 if(s.side.length){w.appendChild(h("h4",{text:"✨ أعمال جانبية"}));w.appendChild(h("ul",{class:"side"},s.side.map(function(x){return h("li",{text:String(x).replace(/^(جانبية|ملحق)\s*:\s*/,"")})})))}
 return w}

/* ---------- modal ---------- */
function findEp(id){var a=loaded();for(var i=0;i<a.length;i++)if(a[i].id===id)return a[i];return SER.extra[id]}
var lastFocus=null;
function openModal(id,fromHash){var e=findEp(id);if(!e)return;
 if(!fromHash&&!(S.route&&S.route.ep===id)){S.route=S.route||{v:"home"};S.route.ep=id;history.pushState({epModal:1},"",location.pathname+location.search+"#/ep/"+encodeURIComponent(id))}
 S.open=id;if(!lastFocus||$("modal").hidden)lastFocus=document.activeElement;
 var now=Date.now(),c=clock(e.t),l=dlabel(dkey(e.t),today()),mb=$("modal-body");mb.textContent="";
 seedMedia(e.anilist_id,e.series_info);var title=titleOf(e),alt=[e.title_en,e.title].filter(function(x,i,a){return x&&x!==title&&a.indexOf(x)===i});
 mb.appendChild(h("div",{class:"m-hero","data-c":""},art(e,"m-bg","banner"),h("div",{class:"m-hin"},art(e,"m-poster"),
  h("div",{class:"m-ht"},h("h2",{id:"m-title"},e.anilist_id?h("a",{href:"#/series/"+e.anilist_id,class:"m-tl",text:title}):title),epTitle(e)?h("p",{class:"ep-name",text:"الحلقة "+e.episode+": "+epTitle(e)}):null,alt.length?h("p",{class:"alt",text:alt.join(" · ")}):null,
   h("div",{class:"m-when"},h("span",{class:"time big"},h("b",{text:c.hm}),h("small",{text:c.ap+" · "+(l.rel||l.wd)+" · "+tzLabel()})),stEl(e,now)),
  h("div",{class:"card-acts m-acts"},shareBtn(function(){return pageUrl("#/ep/"+encodeURIComponent(e.id))},function(){return title+" — الحلقة "+e.episode+" | رسومي"},"مشاركة"),favBtn(e))))));
 var bd=h("div",{class:"m-body"},
  h("div",{class:"tags"},tagsFor(e,true),genreTags(e)),
  h("h3",{class:"sec-h",text:"🎬 شاهدها رسميًا"}),platRow(e,true),
  e.links.length&&e.links[0].level==="home"?h("p",{class:"muted small",text:"رابط الحلقة المباشر في المنصة لم يُضَف بعد؛ الرابط الحالي للموقع الرسمي."}):null,
  h("h3",{class:"sec-h",text:"🗂 قواعد البيانات (لكل قاعدة ترقيمها الخاص)"}),dbRow(e,true),
  storyBox(e),
  h("div",{class:"m-foot"},e.anilist_id?ext("https://anilist.co/anime/"+e.anilist_id,"btn-ghost","AniList ↗"):null,e.mal_id?ext("https://myanimelist.net/anime/"+e.mal_id,"btn-ghost","MyAnimeList ↗"):null,
   e.anilist_id?h("a",{href:"#/series/"+e.anilist_id,class:"btn-grad",text:"📚 كل حلقات العمل ومواعيدها"}):null));
 mb.appendChild(bd);
 var m=$("modal");m.hidden=false;document.body.classList.add("noscroll");requestAnimationFrame(function(){m.classList.add("show");m.querySelector(".modal-panel").focus()})}
function closeModal(fromRoute){var m=$("modal");if(m.hidden)return;
 if(!fromRoute&&history.state&&history.state.epModal){history.back();return}
 if(!fromRoute)leaveEpHash();
 if(S.route)delete S.route.ep;
 S.open=null;m.classList.remove("show");document.body.classList.remove("noscroll");
 setTimeout(function(){if(!S.open)m.hidden=true},RM?0:280);if(lastFocus&&lastFocus.focus)lastFocus.focus()}

/* ---------- motion: reveal + tilt ---------- */
var io="IntersectionObserver" in window&&!RM?new IntersectionObserver(function(es){es.forEach(function(x){if(x.isIntersecting){x.target.classList.add("in");io.unobserve(x.target)}})},{rootMargin:"0px 0px -6% 0px"}):null;
function reveal(){var cs=document.querySelectorAll(".rv:not(.in)");cs.forEach(function(c,i){if(io){c.style.transitionDelay=Math.min(i%12,10)*45+"ms";io.observe(c)}else c.classList.add("in")});
 if(cs.length)setTimeout(function(){cs.forEach(function(c){if(!c.classList.contains("in")){c.style.transitionDelay="0ms";c.classList.add("in")}})},2500)}
if(FINE&&!RM){
 document.addEventListener("pointermove",function(ev){var c=ev.target.closest&&ev.target.closest(".card,.spot,.tile");if(!c)return;var r=c.getBoundingClientRect(),x=(ev.clientX-r.left)/r.width,y=(ev.clientY-r.top)/r.height;
  c.style.setProperty("--mx",(x*100).toFixed(1)+"%");c.style.setProperty("--my",(y*100).toFixed(1)+"%");
  if(c.classList.contains("card")){c.style.setProperty("--ry",((x-.5)*7).toFixed(2)+"deg");c.style.setProperty("--rx",((.5-y)*7).toFixed(2)+"deg")}},{passive:true});
 document.addEventListener("pointerout",function(ev){var c=ev.target.closest&&ev.target.closest(".card");if(c&&!c.contains(ev.relatedTarget)){c.style.setProperty("--rx","0deg");c.style.setProperty("--ry","0deg")}},{passive:true});
}

/* ---------- share (Web Share API, copy-link fallback) ---------- */
function pageUrl(hash){return location.origin+location.pathname+(hash||location.hash||"")}
function copyText(t){if(navigator.clipboard&&window.isSecureContext)return navigator.clipboard.writeText(t);
 return new Promise(function(res,rej){var ta=h("textarea",{style:"position:fixed;opacity:0;top:0"});ta.value=t;document.body.appendChild(ta);ta.select();
  try{document.execCommand("copy")?res():rej()}catch(e){rej(e)}ta.remove()})}
function shareLink(url,title,text){
 if(navigator.share){navigator.share({title:title,text:text||title,url:url}).catch(function(err){if(err&&err.name==="AbortError")return;copyText(url).then(function(){toast([h("b",{text:"🔗 نُسخ الرابط"})])},function(){})});return}
 copyText(url).then(function(){toast([h("b",{text:"🔗 نُسخ الرابط: "}),h("bdi",{text:url})])},function(){prompt("انسخ الرابط:",url)})}
function shareBtn(getUrl,getTitle,label,cls){var b=h("button",{type:"button",class:"share-btn "+(cls||""),"aria-label":label||"مشاركة",title:label||"مشاركة"},h("span",{"aria-hidden":"true",text:"↗"}),label?h("span",{text:label}):null);
 b.addEventListener("click",function(ev){ev.preventDefault();ev.stopPropagation();shareLink(getUrl(),getTitle())});return b}

/* ---------- toasts ---------- */
function toast(html){var t=h("div",{class:"toast"},html);$("toasts").appendChild(t);setTimeout(function(){t.classList.add("bye");setTimeout(function(){t.remove()},400)},6500)}


/* ---------- time zone UI: first-visit banner + header selector ---------- */
function tzUI(){
 var n=$("tz-name");if(n){n.textContent="";n.appendChild(document.createTextNode(tzCity(TZ)+" "));n.appendChild(h("bdi",{text:"("+offStr(offMin(TZ))+")"}))}
 var b=$("tz-btn");if(b)b.title="المنطقة الزمنية: "+TZ+" · "+offStr(offMin(TZ))+" — اضغط للتغيير";
 var t=$("tag-tz");if(t)t.textContent="بتوقيت "+tzLabel();
 var f=$("foot-tz");if(f)f.textContent="بتوقيت "+tzLabel();
}
var TZALL=null;
function tzAll(){if(TZALL)return TZALL;var a=[];try{a=Intl.supportedValuesOf("timeZone")}catch(e){}
 if(!a.length)a=Object.keys(TZAR);
 TZALL=a.map(function(z){return{z:z,name:tzCity(z),hay:norm(z.replace(/[\/_]/g," ")+" "+tzCity(z))}});return TZALL}
function tzItem(mode,label,sub,on,extra){
 return h("li",null,h("button",{type:"button",class:"tz-opt"+(on?" on":""),role:"option","aria-selected":on,"data-mode":mode},
  h("span",{class:"tz-opt-n",text:label}),h("span",{class:"tz-opt-s",text:sub}),extra||null,on?h("span",{class:"tz-check",text:"✓"}):null))}
function tzFillList(q){var ul=$("tz-list");ul.textContent="";var nq=norm(q||""),cur=TZS.mode;
 var top=[["device","توقيت جهازي ("+tzCity(TZB)+")",TZB+" · "+offStr(offMin(TZB))],["riyadh","الرياض","Asia/Riyadh · "+offStr(offMin(TZR))]];
 if(TZB===TZR)top.shift();
 top.forEach(function(x){if(!nq||fuzzy(nq,norm(x[1]+" "+x[2])))ul.appendChild(tzItem(x[0],x[1],x[2],cur===x[0]))});
 var list=tzAll().filter(function(x){return x.z!==TZR}).map(function(x){return{x:x,sc:fuzzy(nq,x.hay)}}).filter(function(o){return o.sc>0})
  .sort(function(a,b){return nq?(b.sc-a.sc):((TZAR[b.x.z]?1:0)-(TZAR[a.x.z]?1:0))||a.x.name.localeCompare(b.x.name,"ar")}).slice(0,nq?40:80);
 list.forEach(function(o){var z=o.x.z;ul.appendChild(tzItem(z,o.x.name,z+" · "+offStr(offMin(z)),cur===z))});
 if(!ul.children.length)ul.appendChild(h("li",{class:"muted tz-none",text:"لا توجد نتائج."}))}
function tzOpen(open){var p=$("tz-pop");if(open==null)open=p.hidden;p.hidden=!open;$("tz-btn").setAttribute("aria-expanded",open);
 if(open){$("tz-q").value="";tzFillList("");setTimeout(function(){$("tz-q").focus()},30)}}
function tzBanner(){var bn=$("tz-banner");if(!bn)return;
 if(TZS.ask||zEq(TZB,TZR)){bn.hidden=true;return}
 $("tz-banner-t").textContent="";
 $("tz-banner-t").appendChild(document.createTextNode("يبدو أنك في منطقة زمنية مختلفة ("));
 $("tz-banner-t").appendChild(h("b",{text:tzCity(TZB)+" · "+offStr(offMin(TZB))}));
 $("tz-banner-t").appendChild(document.createTextNode("). هل تريد عرض المواعيد بتوقيتك؟"));
 bn.hidden=false;requestAnimationFrame(function(){bn.classList.add("show")})}
function tzBannerHide(){var bn=$("tz-banner");bn.classList.remove("show");setTimeout(function(){bn.hidden=true},RM?0:300)}
function tzInit(){
 TZ=TZS.mode==="device"?TZB:(TZS.mode!=="riyadh"&&validZone(TZS.mode))?TZS.mode:TZR;tzUI();tzBanner();
 $("tz-btn").addEventListener("click",function(ev){ev.stopPropagation();tzOpen()});
 $("tz-q").addEventListener("input",function(){tzFillList(this.value)});
 $("tz-list").addEventListener("click",function(ev){var b=ev.target.closest("[data-mode]");if(!b)return;tzOpen(false);setTZ(b.dataset.mode,true);toast([h("b",{text:"🌍 المنطقة الزمنية: "}),tzLabel()])});
 document.addEventListener("click",function(ev){if(!$("tz-pop").hidden&&!ev.target.closest(".tz-wrap"))tzOpen(false)});
 document.addEventListener("keydown",function(ev){if(ev.key==="Escape"&&!$("tz-pop").hidden)tzOpen(false)});
 $("tz-yes").addEventListener("click",function(){tzBannerHide();setTZ("device",true)});
 $("tz-no").addEventListener("click",function(){tzBannerHide();setTZ("riyadh",false)});
}

/* ---------- routing ---------- */
function uniq(a){var o=[],s={};a.forEach(function(x){if(!s[x]){s[x]=1;o.push(x)}});return o}
// Day-tab counts in another zone: each Riyadh day file is small, so preload the few Riyadh files that overlap the visible tabs
// (at most ~9 files, only while the zone differs from Riyadh). Exact counts come from the episodes themselves.
function needNeighbours(){var nk=today(),l=[];
 if(offMin(TZ)!==offMin(TZR)||rFilesFor(nk).length>1){
  allDays().forEach(function(d){var k1=dkey(wallToUtc(d,TZR)),k2=dkey(wallToUtc(addDays(d,1),TZR)-1e3);
   if((k1>=addDays(nk,-6)||k2>=addDays(nk,-6))&&!S.days[d])l.push(d)})}
 l=uniq(l);return l.length?Promise.all(l.map(loadDay)):Promise.resolve()}
function ensureDays(){if(!S.idx||!S.route)return Promise.resolve();var nk=today(),l=uniq(rFilesFor(nk).concat(rFilesFor(addDays(nk,-1)),S.route.v==="day"?rFilesFor(S.route.d):[]));return Promise.all(l.map(loadDay))}
function route(){
 var m=location.hash.replace(/^#\/?/,"").split("/"),r;
 if(m[0]==="day"&&/^\d{4}-\d{2}-\d{2}$/.test(m[1]||""))r={v:m[1]===today()?"home":"day",d:m[1]};
 else if((m[0]==="series"||m[0]==="anime")&&m[1])r={v:"series",id:decodeURIComponent(m[1])};
 else if(m[0]==="shows")r={v:"shows"};
 else if(m[0]==="week")r={v:"week"};
 else if(m[0]==="favs")r={v:"favs"};
 else if(m[0]==="ep"&&m[1]){var prev0=S.route;r=prev0&&prev0.v!=="ep"?{v:prev0.v,d:prev0.d,id:prev0.id,ep:decodeURIComponent(m[1])}:{v:"home",ep:decodeURIComponent(m[1])}}
 else r={v:"home"};
 var prev=S.route;S.route=r;
 if(!r.ep){var me=history.state&&history.state.epModal;closeModal(true);if(me)history.replaceState(null,"",location.href)}
 if(prev&&(r.v!==prev.v||r.id!==prev.id))window.scrollTo({top:0,behavior:"auto"});
 var need,nk=today();
 // On open: only today + yesterday. Older days load on demand (tabs / date / button).
 var base=uniq(rFilesFor(nk).concat(rFilesFor(addDays(nk,-1))));
 if(r.v==="day")base=base.concat(rFilesFor(r.d));
 base=uniq(base).map(loadDay);
 if(r.v==="week"||r.v==="favs")base=base.concat(allDays().map(loadDay));
 // series/shows pages: series files if published, otherwise every saved day (on demand, only for these pages)
 if(r.v==="series")need=Promise.all(base.concat([loadSeriesIndex()])).then(function(){return SER.idx?loadSeriesFile(r.id):null}).then(function(){if(!SER.files[r.id])return loadAllDays()});
 else if(r.v==="shows")need=Promise.all(base.concat([loadSeriesIndex()])).then(function(){if(!SER.idx)return loadAllDays()});
 else need=Promise.all(base);
 need.then(ensureNext).then(function(){if(S.route!==r)return;
  needNeighbours().then(function(){if(S.route!==r)return;render(!S.first);if(r.ep)openEpFromHash(r.ep)})});
}
// #/ep/<id>: open that episode's details (shareable link). Looks in loaded days, then the show's archive file, then older day files.
function epSeriesId(id){var m=/^al(\d+)-e/.exec(id);return m?m[1]:null}
function openEpFromHash(id){
 if(S.open===id&&!$("modal").hidden)return;
 if(findEp(id)){openModal(id,true);return}
 var sid=epSeriesId(id),p=sid?loadSeriesFile(sid):Promise.resolve(null);
 p.then(function(){if(S.route.ep!==id)return;if(sid)seriesEpisodes(sid);if(findEp(id)){openModal(id,true);return}
  return loadAllDays().then(function(){if(S.route.ep!==id)return;if(findEp(id))openModal(id,true);else toast([h("b",{text:"لم نعثر على هذه الحلقة في البيانات المحفوظة."})])})})}
function leaveEpHash(){if(S.route&&S.route.ep){var u=S.route;delete S.route.ep;
  history.replaceState(history.state,"",location.pathname+location.search+(u.v==="series"?"#/series/"+u.id:u.v==="shows"?"#/shows":u.v==="day"&&u.d?"#/day/"+u.d:"#/"))}}
// the countdown needs the next episode: if nothing is still to come in today's file, load the next future day only
function ensureNext(){var now=Date.now();if(loaded().filter(function(e){return e.t>now}).length>=4)return;
 var f=allDays().filter(function(d){return d>today()&&!S.days[d]})[0];if(f)return loadDay(f)}
function loadOlder(){var b=$("older");b.disabled=true;var d=olderDay();if(!d)return;
 location.hash="#/day/"+d}

/* ---------- live tick (exact-minute flip from air_time_utc) ---------- */
function tick(){var now=Date.now(),c=clock(now);
 $("clock").textContent=c.hm+":"+p2(new Date(now).getUTCSeconds())+" "+c.ap;
 // detect episodes that just flipped to aired → toast
 loaded().forEach(function(e){if(e.t<=now&&!S.aired[e.id]){S.aired[e.id]=1;if(!S.boot&&now-e.t<6e4*5)toast([h("b",{text:"🎉 صدرت الآن: "}),titleOf(e)+" — الحلقة "+e.episode])}});
 S.boot=false;
 if(signature()!==S.sig){var nx=nextUp(now);if(!nx)ensureNext();render(true);return}
 var els=document.querySelectorAll('[data-role="s"]');for(var i=0;i<els.length;i++)status(els[i],+els[i].dataset.t,now);
 var dg=document.querySelector('[data-role="digits"]');if(dg)setDigits(dg,+dg.dataset.t-now);
 var nc=document.querySelector('[data-role="nowclock"]');if(nc)nc.textContent=c.hm+" "+c.ap}

/* ---------- periodic data refresh (publisher pushes every ~2 min) ---------- */
function refresh(){loadIndex().then(function(idx){if(!idx||!idx.days)return;var old=S.idx;idx.days.sort(function(a,b){return a.d<b.d?1:-1});S.idx=idx;setUpdated();
 var jobs=[];Object.keys(S.days).forEach(function(d){var inf=dayInfo(d);if(inf&&S.days[d].u!==inf.u)jobs.push(loadDay(d,true))});
 if(jobs.length||JSON.stringify(old.days)!==JSON.stringify(idx.days))Promise.all(jobs).then(function(){render(true);if(S.open&&findEp(S.open)&&jobs.length){}})}).catch(function(){})}
function credits(){var el=$("credits");if(!el)return;var a=S.idx&&S.idx.attribution;el.textContent="";
 if(!Array.isArray(a)||!a.length){if(typeof a==="string"&&a){el.textContent=a;return}el.textContent="المصادر: AniList، AniDB، TMDB، TheTVDB، animap، Anime-ID-Mapping-Dump";return}
 el.appendChild(document.createTextNode("المصادر: "));var notes=[];
 a.forEach(function(x,i){if(typeof x==="string")x={name:x};if(!x||!x.name)return;if(i)el.appendChild(document.createTextNode("، "));
  var lab=x.name+(x.license?" ("+x.license+")":""),u=safeUrl(x.url);
  el.appendChild(u?ext(u,"credit",lab):h("span",{text:lab}));
  if(x.note&&notes.indexOf(x.note)<0)notes.push(x.note)});
 var tn=$("tmdb-note");if(tn){if(notes.length)tn.textContent=notes.join(" · ");tn.hidden=!notes.length&&!tn.textContent}}
function setUpdated(){credits();$("updated").textContent="آخر تحديث للبيانات: "+stamp(S.idx.updated)+" ("+tzLabel()+") · يتحدّث تلقائيًا"}
function fillPlatforms(){var sel=$("platform"),c={},have={};[].forEach.call(sel.options,function(o){have[o.value]=1});
 loaded().forEach(function(e){e.links.forEach(function(p){c[p.name]=(c[p.name]||0)+1})});
 Object.keys(c).sort(function(a,b){return c[b]-c[a]||a.localeCompare(b)}).forEach(function(n){if(!have[n])sel.appendChild(h("option",{value:n,text:n}))})}

function init(idx){
 S.idx=idx;S.idx.days.sort(function(a,b){return a.d<b.d?1:-1});setUpdated();
 var ds=allDays();if(ds.length){$("date").min=dkey(wallToUtc(ds[0],TZR));$("date").max=dkey(wallToUtc(addDays(ds[ds.length-1],1),TZR)-1e3)}
 tzInit();S.boot=true;window.addEventListener("hashchange",route);
 window.addEventListener("popstate",function(){if(!$("modal").hidden&&!/^#\/ep\//.test(location.hash))closeModal(true)});
 route();setInterval(tick,1e3);setInterval(refresh,6e4);
}

/* ---------- events ---------- */
var qT;$("q").addEventListener("input",function(){var v=norm(this.value);clearTimeout(qT);qT=setTimeout(function(){S.q=v;if(S.idx)render(true)},120)});
document.addEventListener("keydown",function(ev){
 if(ev.key==="Escape")closeModal();
 if(ev.key==="/"&&document.activeElement.tagName!=="INPUT"){ev.preventDefault();$("q").focus()}});
document.querySelectorAll(".seg").forEach(function(g){g.addEventListener("click",function(ev){var b=ev.target.closest("button");if(!b)return;
 g.querySelectorAll("button").forEach(function(x){x.classList.toggle("on",x===b)});S[g.dataset.key]=b.dataset.v;if(S.idx)render(true)})});
$("platform").addEventListener("change",function(){S.pl=this.value;if(S.idx)render(true)});
$("sort").addEventListener("change",function(){S.sort=this.value;if(S.idx)render(true)});
$("favs").addEventListener("click",function(){S.fav=!S.fav;this.classList.toggle("on",S.fav);this.setAttribute("aria-pressed",S.fav);if(S.idx)render(true)});
$("date").addEventListener("change",function(){if(this.value)location.hash="#/day/"+this.value});
$("older").addEventListener("click",loadOlder);
$("theme").addEventListener("click",function(){var r=document.documentElement,t=r.dataset.theme==="light"?"dark":"light";r.dataset.theme=t;try{localStorage.setItem("rusumi:theme",t)}catch(e){}themeIcon()});
function themeIcon(){$("theme").textContent=document.documentElement.dataset.theme==="light"?"☀️":"🌙"}themeIcon();
document.addEventListener("click",function(ev){var t=ev.target;
 var f=t.closest("[data-fav]");if(f){ev.preventDefault();ev.stopPropagation();toggleFav(f.dataset.fav);return}
 if(t.closest("[data-close]")){closeModal();return}
 if(t.closest("a,select,input,label"))return;
 var o=t.closest("[data-open]");if(o){openModal(o.dataset.open);return}
 var c=t.closest(".card");if(c&&!t.closest(".modal"))openModal(c.dataset.id)});
document.addEventListener("keydown",function(ev){var t=ev.target;
 if(!ev.shiftKey&&ev.key!=="Tab"&&ev.key!=="Enter"&&ev.key!==" "&&ev.key!=="ArrowLeft"&&ev.key!=="ArrowRight")return;
 if((ev.key==="Enter"||ev.key===" ")&&t.matches&&t.matches('.poster[data-open]')){ev.preventDefault();openModal(t.dataset.open);return}
 // arrow keys move between day tabs (RTL: ArrowLeft = next tab)
 if((ev.key==="ArrowLeft"||ev.key==="ArrowRight")&&t.matches&&t.matches("#tabs .tab")){var tabs=[].slice.call(document.querySelectorAll("#tabs .tab")),i=tabs.indexOf(t);
  var n=ev.key==="ArrowLeft"?i+1:i-1;if(tabs[n]){ev.preventDefault();tabs[n].focus()}}
 // modal focus trap
 if(ev.key==="Tab"&&!$("modal").hidden){var f=[].slice.call($("modal").querySelectorAll('a[href],button:not([disabled]),input,select,summary,[tabindex]:not([tabindex="-1"])')).filter(function(x){return x.offsetParent!==null});
  if(!f.length)return;var first=f[0],last=f[f.length-1];
  if(ev.shiftKey&&(document.activeElement===first||document.activeElement===$("modal").querySelector(".modal-panel"))){ev.preventDefault();last.focus()}
  else if(!ev.shiftKey&&document.activeElement===last){ev.preventDefault();first.focus()}}});
favCount();
function goSearch(){var r=S.route||{v:"home"},inp;
 if(r.v==="shows"){inp=$("sq")}
 else{if(r.v==="series"){location.hash="#/";setTimeout(goSearch,300);return}inp=$("q")}
 if(!inp)return;var bar=inp.closest(".tools")||inp;bar.scrollIntoView({behavior:RM?"auto":"smooth",block:"center"});setTimeout(function(){inp.focus({preventScroll:true})},RM?0:350)}
var sg=$("search-go");if(sg)sg.addEventListener("click",goSearch);
document.querySelectorAll(".bnav [data-search]").forEach(function(b){b.addEventListener("click",goSearch)});
function boot(){loadIndex().then(init).catch(function(){$("updated").textContent="تعذّر تحميل البيانات.";
 var v=$("view");v.textContent="";v.removeAttribute("aria-busy");$("showcase").textContent="";
 var b=h("button",{type:"button",class:"btn-grad",text:"↻ إعادة المحاولة"});b.onclick=function(){b.disabled=true;boot()};
 v.appendChild(h("div",{class:"glass pad state"},h("span",{class:"empty-ico","aria-hidden":"true",text:"📡"}),h("h2",{text:"تعذّر تحميل البيانات"}),h("p",{class:"muted",text:"تحقّق من اتصالك بالإنترنت ثم أعد المحاولة."}),b))})}
boot();
// canonical + og:url follow whichever mirror the visitor is on (GitLab or GitHub Pages)
(function(){var u=location.origin+location.pathname.replace(/index\.html$/,"");var c=$("canon");if(c)c.href=u;
 document.querySelectorAll('meta[property="og:url"]').forEach(function(m){m.content=u});
 document.querySelectorAll('meta[property="og:image"],meta[name="twitter:image"]').forEach(function(m){m.content=u+"og.png"})})();
if("serviceWorker" in navigator&&/^https?:$/.test(location.protocol))window.addEventListener("load",function(){navigator.serviceWorker.register("sw.js").catch(function(){})});
var skip=document.querySelector("[data-skip]");if(skip)skip.addEventListener("click",function(ev){ev.preventDefault();var v=$("view");v.focus({preventScroll:false})});
})();
