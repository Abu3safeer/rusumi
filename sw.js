/* رسومي service worker — tiny. shell + data: network-first (cached copy only offline); covers /c/*.webp: cache-first. */
var V="rusumi-v4",SHELL=V+"-shell",DATA=V+"-data",IMG=V+"-img";
var CORE=["./","index.html","app.js","style.css","manifest.webmanifest","icon.svg","icon-192.png"];
self.addEventListener("install",function(e){e.waitUntil(caches.open(SHELL).then(function(c){return Promise.all(CORE.map(function(u){return c.add(new Request(u,{cache:"reload"})).catch(function(){})}))}).then(function(){return self.skipWaiting()}))});
self.addEventListener("activate",function(e){e.waitUntil(caches.keys().then(function(ks){return Promise.all(ks.filter(function(k){return k.indexOf(V)!==0}).map(function(k){return caches.delete(k)}))}).then(function(){return self.clients.claim()}))});
function netFirst(req,name,ign){return fetch(req).then(function(r){if(r&&r.ok){var cp=r.clone();caches.open(name).then(function(c){c.put(req,cp)})}return r}).catch(function(){return caches.match(req,{ignoreSearch:!!ign}).then(function(m){return m||Response.error()})})}
function cacheFirst(req,name){return caches.open(name).then(function(c){return c.match(req).then(function(m){return m||fetch(req).then(function(r){if(r&&r.ok)c.put(req,r.clone());return r})})})}
self.addEventListener("fetch",function(e){var r=e.request;if(r.method!=="GET")return;var u=new URL(r.url);if(u.origin!==location.origin)return;
 var p=u.pathname;
 if(/\/c\/[^\/]+\.webp$/.test(p)){e.respondWith(cacheFirst(r,IMG));return}
 if(/\/data\//.test(p)){e.respondWith(netFirst(r,DATA,true));return}
 e.respondWith(netFirst(r,SHELL,r.mode==="navigate"))});
