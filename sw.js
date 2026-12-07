/* رسومي service worker — small on purpose.
   shell (html/js/css/icons): network-first, cached copy only when offline
   data/index.json + data/series/*: network-first (always fresh online), cached copy offline
   data/days/*.json?v=<updated>: URL is versioned by the publisher, so cache-first is exact (a new version = a new URL)
   cover images (anilist): cache-first, capped          fonts: stale-while-revalidate */
var V="rusumi-v1",SHELL=V+"-shell",DATA=V+"-data",IMG=V+"-img",FONT=V+"-font";
var CORE=["./","index.html","app.js","style.css","manifest.webmanifest","icon.svg","icon-192.png"];
self.addEventListener("install",function(e){e.waitUntil(caches.open(SHELL).then(function(c){return Promise.all(CORE.map(function(u){return c.add(new Request(u,{cache:"reload"})).catch(function(){})}))}).then(function(){return self.skipWaiting()}))});
self.addEventListener("activate",function(e){e.waitUntil(caches.keys().then(function(ks){return Promise.all(ks.filter(function(k){return k.indexOf(V)!==0}).map(function(k){return caches.delete(k)}))}).then(function(){return self.clients.claim()}))});
function trim(name,max){caches.open(name).then(function(c){c.keys().then(function(ks){if(ks.length>max)ks.slice(0,ks.length-max).forEach(function(k){c.delete(k)})})})}
function netFirst(req,cache,ignoreSearch){return fetch(req).then(function(r){if(r&&r.ok){var cp=r.clone();caches.open(cache).then(function(c){c.put(req,cp)})}return r})
 .catch(function(){return caches.match(req,{ignoreSearch:!!ignoreSearch}).then(function(m){return m||Response.error()})})}
function cacheFirst(req,cache,max){return caches.match(req).then(function(m){if(m)return m;
 return fetch(req).then(function(r){if(r&&(r.ok||r.type==="opaque")){var cp=r.clone();caches.open(cache).then(function(c){c.put(req,cp);trim(cache,max)})}return r})})}
function swr(req,cache){return caches.open(cache).then(function(c){return c.match(req).then(function(m){var f=fetch(req).then(function(r){if(r&&(r.ok||r.type==="opaque"))c.put(req,r.clone());return r}).catch(function(){return m});return m||f})})}
self.addEventListener("fetch",function(e){var r=e.request;if(r.method!=="GET")return;var u=new URL(r.url);
 if(u.origin===location.origin){
  var p=u.pathname;
  if(/\/data\/days\/[^\/]+\.json$/.test(p)){e.respondWith(u.search?cacheFirst(r,DATA,40):netFirst(r,DATA));trimLater(DATA,40);return}
  if(/\/data\//.test(p)){e.respondWith(netFirst(r,DATA,true));return}
  e.respondWith(netFirst(r,SHELL,r.mode==="navigate"));return}
 if(/(^|\.)anilist\.co$/.test(u.hostname)&&/^s\d*\.anilist\.co$|cdn/.test(u.hostname)&&r.destination==="image"){e.respondWith(cacheFirst(r,IMG,200));return}
 if(/fonts\.(googleapis|gstatic)\.com$/.test(u.hostname)){e.respondWith(swr(r,FONT))}});
var tl=0;function trimLater(n,m){var t=Date.now();if(t-tl>6e4){tl=t;trim(n,m)}}
