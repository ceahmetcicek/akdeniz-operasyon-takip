(function(){
  var VER=3, BOX=900, B=5, G=5, N=220, M=4, CAP=6050, MAXP=6032;
  var root=null, canvas=null, ctx=null, badge=null, cell=null, cctx=null, imgData=null, closed=false;
  var UX={S:BOX,u:1,dpr:1};
  var TBL=(function(){var t=new Uint32Array(256);for(var n=0;n<256;n++){var c=n;for(var k=0;k<8;k++){c=(c&1)?(0xEDB88320^(c>>>1)):(c>>>1);}t[n]=c>>>0;}return t;})();
  function sleep(ms){return new Promise(function(r){setTimeout(r,ms);});}
  function crc32(u8,len){var c=0xFFFFFFFF;for(var i=0;i<len;i++){c=TBL[(c^u8[i])&255]^(c>>>8);}return (c^0xFFFFFFFF)>>>0;}
  function mkframe(payload,tid,idx,total,flags){
    var out=new Uint8Array(14+payload.length+4), dv=new DataView(out.buffer);
    out[0]=86;out[1]=68;out[2]=66;out[3]=49;out[4]=1;out[5]=flags&255;
    dv.setUint16(6,tid&65535,true);dv.setUint16(8,idx&65535,true);dv.setUint16(10,total&65535,true);dv.setUint16(12,payload.length,true);
    out.set(payload,14);
    dv.setUint32(14+payload.length,crc32(out,14+payload.length),true);
    return out;
  }
  async function framesFor(obj,gz,forceTid){
    var raw=new TextEncoder().encode(JSON.stringify(obj===undefined?null:obj)), flags=0;
    if(gz && raw.length>200 && typeof CompressionStream!=='undefined'){
      try{
        var st=new Blob([raw]).stream().pipeThrough(new CompressionStream('gzip'));
        raw=new Uint8Array(await new Response(st).arrayBuffer()); flags|=8;
      }catch(e){}
    }
    var tid=(forceTid!=null&&forceTid>=0&&forceTid<65536)?(forceTid|0):((Math.random()*65536)|0);
    var total=Math.max(1,Math.ceil(raw.length/MAXP)), out=[];
    for(var i=0;i<total;i++){
      var f=flags, part=raw.subarray(i*MAXP,Math.min(raw.length,(i+1)*MAXP));
      if(i===0) f|=1; if(i===total-1) f|=2;
      out.push(mkframe(part,tid,i,total,f));
    }
    return out;
  }
  function ui(){
    if(root) return;
    var S=Math.min(BOX,Math.max(360,innerWidth-24),Math.max(360,innerHeight-24));
    var dpr=Math.max(1,Math.min(3,devicePixelRatio||1)), u=S/BOX;
    UX={S:S,u:u,dpr:dpr};
    root=document.createElement('div');
    root.style.cssText='position:fixed;z-index:2147483647;pointer-events:none;';
    var wrap=document.createElement('div');
    wrap.style.cssText='position:fixed;left:'+Math.round((innerWidth-S)/2)+'px;top:'+Math.round((innerHeight-S)/2)+'px;width:'+S+'px;height:'+S+'px;';
    canvas=document.createElement('canvas');
    canvas.width=Math.round(S*dpr); canvas.height=Math.round(S*dpr);
    canvas.style.cssText='width:'+S+'px;height:'+S+'px;display:block;image-rendering:pixelated;';
    badge=document.createElement('div');
    badge.style.cssText='position:absolute;left:0;top:-20px;height:16px;padding:1px 6px;font:12px monospace;background:#000;color:#0f0;white-space:nowrap;';
    badge.textContent='VDI veri hazirlaniyor';
    wrap.appendChild(canvas); wrap.appendChild(badge); root.appendChild(wrap);
    document.documentElement.appendChild(root);
    ctx=canvas.getContext('2d');
    cell=document.createElement('canvas'); cell.width=N; cell.height=N; cctx=cell.getContext('2d'); imgData=cctx.createImageData(N,N);
    for(var i=3;i<imgData.data.length;i+=4){imgData.data[i]=255;}
  }
  function draw(fr){
    var W=canvas.width,H=canvas.height,u=UX.u,dpr=UX.dpr;
    ctx.fillStyle='#000'; ctx.fillRect(0,0,W,H);
    var b=B*u*dpr; ctx.fillStyle='#f0f';
    ctx.fillRect(0,0,W,b); ctx.fillRect(0,H-b,W,b); ctx.fillRect(0,0,b,H); ctx.fillRect(W-b,0,b,H);
    var d=imgData.data;
    for(var i=0;i<CAP;i++){
      var bit=(fr[i>>3]>>(7-(i&7)))&1, v=bit?255:0;
      d[i*4]=v; d[i*4+1]=v; d[i*4+2]=v;
    }
    cctx.putImageData(imgData,0,0);
    ctx.imageSmoothingEnabled=false;
    var m=M*u*dpr, gx=(B+G)*u*dpr, gy=(B+G)*u*dpr;
    ctx.drawImage(cell,0,0,N,N,gx,gy,N*m,N*m);
  }
  async function send(obj,opt){
    opt=opt||{};
    var frames=await framesFor(obj,opt.gz!==false,opt.tid);
    ui(); closed=false;
    var dur=opt.dur||600, passes=opt.passes||3;
    for(var p=0;p<passes;p++){
      for(var i=0;i<frames.length;i++){
        if(closed) return 'closed';
        draw(frames[i]);
        if(badge) badge.textContent='VDI veri '+(i+1)+'/'+frames.length+' | gecis '+(p+1)+'/'+passes;
        await sleep(dur);
      }
    }
    if(badge) badge.textContent='VDI veri tamam';
    await sleep(opt.hold||2000);
    close();
    return 'ok';
  }
  function close(){
    closed=true;
    try{if(root&&root.parentNode)root.parentNode.removeChild(root);}catch(e){}
    root=null;canvas=null;ctx=null;badge=null;cell=null;cctx=null;imgData=null;
  }

  async function mml(op,o){
    o=o||{};
    var T=function(){return {tid:o.tid,dur:o.dur,passes:o.passes,hold:o.hold,gz:o.gz};};
    var API='/rest/omc/mml/v1', HOOK=6;
    function findMml(){
      var found=null;
      function walk(win,d){
        if(!win||d>4||found)return;
        try{if(win.document&&win.document.querySelector('.mml-main-neTreeContainer, .mmlNeTreeContainer, .rpt-toolbar-refresh')){found=win;return;}}catch(e){}
        try{Array.prototype.forEach.call(win.document.querySelectorAll('iframe,frame'),function(f){try{if(f.contentWindow)walk(f.contentWindow,d+1);}catch(e){}});}catch(e){}
      }
      walk(window,0); return found;
    }
    var w=findMml();
    if(!w) return send({ok:false,error:'MML Command page not found',chrome_unavailable:true},T());
    try{
      if(w.__omcMmlHook!==HOOK){
        w.__omcMmlHook=HOOK;
        var of=w.fetch;
        w.fetch=function(input,init){
          var url=(typeof input==='string')?input:((input&&input.url)||'');
          try{var m=(''+url).match(/pagetree\/ne\/operation\/([0-9a-f\-]{36})/i);if(m)w.__omcMmlTreeId={id:m[1],at:Date.now()};}catch(e){}
          try{
            var h=init&&init.headers,ro=null;
            if(h){
              if(typeof h.forEach==='function'&&!Array.isArray(h)){h.forEach(function(v,k){if((''+k).toLowerCase()==='roarand')ro=v;});}
              else if(Array.isArray(h)){h.forEach(function(p){if((''+p[0]).toLowerCase()==='roarand')ro=p[1];});}
              else{Object.keys(h).forEach(function(k){if((''+k).toLowerCase()==='roarand')ro=h[k];});}
            }
            if(ro)w.__omcMmlRoarand=ro;
          }catch(e){}
          return of.apply(this,arguments);
        };
        var XO=w.XMLHttpRequest;
        if(XO&&XO.prototype){
          var opn=XO.prototype.open,sh=XO.prototype.setRequestHeader;
          XO.prototype.open=function(m,u){try{var m2=(''+u).match(/pagetree\/ne\/operation\/([0-9a-f\-]{36})/i);if(m2)w.__omcMmlTreeId={id:m2[1],at:Date.now()};}catch(e){}return opn.apply(this,arguments);};
          XO.prototype.setRequestHeader=function(k,v){try{if((''+k).toLowerCase()==='roarand')w.__omcMmlRoarand=v;}catch(e){}return sh.apply(this,arguments);};
        }
      }
    }catch(e){}
    var need=(op==='search'||op==='resolve'||op==='commands'||op==='run');
    var refresh=!!o.refresh||(need&&!w.__omcMmlTreeId);
    if(refresh){
      try{w.__omcMmlTreeId=null;}catch(e){}
      try{var btn=w.document.querySelector('.rpt-toolbar-refresh')||w.document.querySelector('[class*="refresh"]');if(btn)btn.click();}catch(e){}
      var waited=0;
      while(!w.__omcMmlTreeId&&waited<15000){await sleep(300);waited+=300;}
    }
    var treeId=(w.__omcMmlTreeId||{}).id||null;
    function findRoarand(){
      try{if(w.__omcMmlRoarand)return w.__omcMmlRoarand;}catch(e){}
      try{
        var ss=w.sessionStorage;
        for(var i=0;i<ss.length;i++){var kk=ss.key(i)||'',vv=ss.getItem(kk)||'';if(/rand/i.test(kk)&&/^[0-9a-f]{32,72}$/i.test(vv))return vv;}
        for(var j=0;j<ss.length;j++){var v2=ss.getItem(ss.key(j))||'';if(/^[0-9a-f]{48}$/i.test(v2))return v2;}
      }catch(e){}
      return '0171adc2e386b89a8980b0badc5e8395484f1b9a22d7c996';
    }
    var roarand=findRoarand();
    var HDR={'Content-Type':'application/json','Accept':'application/json, text/plain, */*','X-Requested-With':'XMLHttpRequest','roarand':roarand};
    async function call(method,path,body){
      var opt={method:method,headers:HDR,credentials:'include'};
      if(body!==undefined&&body!==null)opt.body=JSON.stringify(body);
      try{
        var r=await fetch(path,opt),txt=await r.text(),j=null;
        try{j=JSON.parse(txt);}catch(e){}
        return {status:r.status,j:j,raw:(j?null:txt.slice(0,240))};
      }catch(e){return {status:0,err:''+e};}
    }
    var out={ok:true,roarand:roarand?roarand.slice(0,12)+'...':null,treeId:treeId};
    if(op==='status'){
      out.hooked=(w.__omcMmlHook===HOOK);
      out.treeAgeMs=w.__omcMmlTreeId?(Date.now()-w.__omcMmlTreeId.at):null;
      return send(out,T());
    }
    if(op==='commands'){
      var cats=await call('GET',API+'/commands/tree-nodes/'+o.ne,null),list=[];
      (function walkNodes(ns){(ns||[]).forEach(function(n){if(n&&n.name)list.push({name:n.name,dsp:n.dspName||''});if(n&&n.childLst)walkNodes(n.childLst);});})(cats.j||[]);
      out.status=cats.status;out.commands=list;return send(out,T());
    }
    if(op==='resolve'){
      if(!treeId){out.ok=false;out.error='treeId yok';return send(out,T());}
      var base0=API+'/pagetree/ne/operation/'+treeId;
      var want=(o.names||[]).map(function(n){return (n||'').trim();}).filter(function(n){return n.length>0;}),resolved=[];
      for(var wi=0;wi<want.length;wi++){
        var nm=want[wi];
        var kf=await call('POST',base0,{name:'filter',values:{filterAction:'set',filterName:'KeywordFilter',filterValue:nm,displayName:nm,visible:true}});
        if(kf.status===404||kf.status===401){out.ok=false;out.error='treeId stale (HTTP '+kf.status+')';out.stale=true;return send(out,T());}
        if(kf.status!==200){out.ok=false;out.error='search failed (HTTP '+kf.status+')';return send(out,T());}
        var nodes0=(kf.j&&kf.j.nodes)||[],found0=[],seen0={};
        nodes0.forEach(function(n){seen0[n.id]=1;if(/^NE=[0-9]+$/.test(n.id))found0.push(n);});
        var frontier0=nodes0.filter(function(n){return !n.leaf&&!/^NE=[0-9]+$/.test(n.id);}),guard0=0;
        while(frontier0.length&&found0.length<40&&guard0++<14){
          var ex0=await call('POST',base0,{name:'expand',nodeIds:frontier0.slice(0,20).map(function(n){return n.id;})});
          var next0=[];
          ((ex0.j&&ex0.j.nodes)||[]).forEach(function(n){if(seen0[n.id])return;seen0[n.id]=1;if(/^NE=[0-9]+$/.test(n.id))found0.push(n);else if(!n.leaf&&!n.expanded)next0.push(n);});
          frontier0=next0;
        }
        var up=nm.replace(/\s+/g,'').toUpperCase(),pick=null;
        for(var fi=0;fi<found0.length;fi++){if((found0[fi].name||'').replace(/\s+/g,'').toUpperCase()===up){pick=found0[fi];break;}}
        if(!pick&&found0.length===1)pick=found0[0];
        resolved.push({name:nm,ne:pick?pick.id:null,neName:pick?pick.name:null,candidates:found0.slice(0,6).map(function(n){return {id:n.id,name:n.name};})});
        await call('POST',base0,{name:'filter',values:{filterAction:'delete',filterName:'KeywordFilter'}});
      }
      out.resolved=resolved;return send(out,T());
    }
    if(op==='search'){
      if(!treeId){out.ok=false;out.error='treeId yok';return send(out,T());}
      var base=API+'/pagetree/ne/operation/'+treeId;
      var f=await call('POST',base,{name:'filter',values:{filterAction:'set',filterName:'KeywordFilter',filterValue:o.keyword,displayName:o.keyword,visible:true}});
      out.status=f.status;
      if(f.status===404||f.status===401){out.ok=false;out.error='treeId stale (HTTP '+f.status+')';out.stale=true;return send(out,T());}
      if(f.status!==200){out.ok=false;out.error='search failed (HTTP '+f.status+')';out.raw=f.raw;return send(out,T());}
      var nodes=(f.j&&f.j.nodes)||[],seen={},found=[];
      out.allCount=f.j&&f.j.allCount;
      nodes.forEach(function(n){seen[n.id]=1;if(/^NE=[0-9]+$/.test(n.id))found.push(n);});
      var frontier=nodes.filter(function(n){return !n.leaf&&!/^NE=[0-9]+$/.test(n.id);}),guard=0;
      while(frontier.length&&found.length<60&&guard++<16){
        var r2=await call('POST',base,{name:'expand',nodeIds:frontier.slice(0,20).map(function(n){return n.id;})});
        var next=[];
        ((r2.j&&r2.j.nodes)||[]).forEach(function(n){if(seen[n.id])return;seen[n.id]=1;if(/^NE=[0-9]+$/.test(n.id))found.push(n);else if(!n.leaf&&!n.expanded)next.push(n);});
        frontier=next;
      }
      out.candidates=found.slice(0,60).map(function(n){return {id:n.id,name:n.name,label:(n.displayName||n.name)};});
      out.steps=guard;out.seen=Object.keys(seen).length;
      await call('POST',base,{name:'filter',values:{filterAction:'delete',filterName:'KeywordFilter'}});
      return send(out,T());
    }
    if(op==='run'){
      var items=o.items||[];
      if(!items.length){out.ok=false;out.error='empty items';return send(out,T());}
      var cmdOf=function(it){return (it&&it.cmd)?it.cmd:(o.command||'');};
      var dns=items.map(function(it){return it.ne;}),ts=Date.now();
      items.forEach(function(it,idx){it.itemId=ts+'_'+(idx+1);});
      var verifiers=[];
      for(var i=0;i<items.length;i++){
        var v=await call('POST',API+'/commands/verifier/results',{dn:items[i].ne,cmds:[{cmd:cmdOf(items[i])}]});
        var cr=(v.j&&v.j.checkResults&&v.j.checkResults[0])||{};
        verifiers.push({status:v.status,errorMessage:(v.j&&v.j.errorMessage)||null,cmd:cr.cmd||null,params:(cr.dispParams||[]).map(function(p){return p.paraDisplayName||p.paraName;})});
      }
      out.verifiers=verifiers;
      var cmdNames=[];
      (function(){var seen={};items.forEach(function(it){var nm=cmdOf(it).split(':')[0].trim();if(nm&&!seen[nm]){seen[nm]=1;cmdNames.push(nm);}});})();
      var right=await call('POST',API+'/common/ne-right',{cmdNames:(cmdNames.length?cmdNames:[o.cmdname||'']),dns:dns}),rights=[];
      ((right.j&&right.j.cmdNeRights)||[]).forEach(function(cn){(cn.neRights||[]).forEach(function(r){rights.push({fdn:r.fdn,right:r.right});});});
      out.right={status:right.status,rights:rights,errorMessage:right.j&&right.j.errorMessage};
      var hr=await call('POST',API+'/commands/high-risk-info',{itemIds:items.map(function(it){return it.itemId;}),dns:dns,commands:items.map(function(it){return cmdOf(it);})});
      out.highRisk={status:hr.status,needSecondaryAuth:hr.j&&hr.j.needSecondaryAuth,highRiskNeCount:hr.j&&hr.j.highRiskNeCount,promptMessage:hr.j&&hr.j.promptMessage};
      if(o.dry){out.dry=true;out.results=[];return send(out,T());}
      var t=await call('POST',API+'/common/tasks',{casSessionId:'',treeId:'',cmdItems:items.map(function(it){return {command:cmdOf(it),fdns:[it.ne],itemId:it.itemId,neNames:[it.name],configGrpFdn:null};})});
      out.tasksStatus=t.status;out.errorCode=t.j&&t.j.errorCode;out.errorMessage=t.j&&t.j.errorMessage;
      out.needSecondaryAuth=t.j&&t.j.needSecondaryAuth;
      if(t.j&&t.j.serialId)out.serialId=t.j.serialId;
      if(t.j&&t.j.execTime!==undefined)out.execTime=t.j.execTime;
      var results=[];
      ((t.j&&t.j.CommandItemResults)||[]).forEach(function(cr,idx){
        var rr=(cr.results||[])[0]||{},src=items[idx]||{};
        var row={site:src.site||src.name||'',ne:src.ne,neName:rr.neName||src.name||'',dn:rr.dn||src.ne,itemStatus:cr.status,result:rr.result||'',report:rr.report||'',exceptionInfo:cr.exceptionInfo||null,command:cmdOf(src)};
        if(src.itemId)row.itemId=src.itemId;
        if(o.voltage||o.compact){row.voltage=voltageOf(row.report);}
        if(o.compact){delete row.report;delete row.exceptionInfo;}
        results.push(row);
      });
      out.results=results;
      if(!results.length&&t.raw)out.raw=t.raw;
      return send(out,T());
    }
    out.ok=false;out.error='unknown op: '+op;
    return send(out,T());
  }

  function voltageOf(report){
    if(!report)return null;
    var m=report.match(/Input\s*Voltage\s*\(\s*0\.1\s*V\s*\)\s*=\s*(-?\d+(?:[.,]\d+)?)/i);
    if(m){var raw=m[1].replace(',','.'),val=parseFloat(raw);if(!isFinite(val))return null;return Math.round((raw.indexOf('.')>=0?val:val/10)*10)/10;}
    var vals=[],inT=false,lines=String(report).replace(/\r/g,'').split('\n');
    for(var i=0;i<lines.length;i++){
      var line=lines[i].trim();
      if(!inT){if(line.indexOf('Input Voltage')>=0&&line.indexOf('(')>=0)inT=true;continue;}
      if(!line||line.charAt(0)==='('||line.indexOf('---')===0||line.indexOf('+++')===0){if(vals.length)break;continue;}
      var toks=line.match(/-?\d+(?:[.,]\d+)?/g);
      if(!toks||toks.length<3)continue;
      var last=toks[toks.length-1].replace(',','.'),v=parseFloat(last);
      if(isFinite(v))vals.push(last.indexOf('.')>=0?v:v/10);
    }
    if(vals.length)return Math.round(Math.min.apply(null,vals)*10)/10;
    return null;
  }

  async function topo(op,o){
    o=o||{};
    var T=function(){return {tid:o.tid,dur:o.dur,passes:o.passes,hold:o.hold,gz:o.gz};};
    var out={ok:false};
    function J(x){return x;}
    var f=document.getElementById('Access_MainTopoTitle');
    if(!f||!f.contentDocument){return send({ok:false,error:'Main Topology iframe not found'},T());}
    var d=f.contentDocument,w=d.defaultView,tok=null;
    try{tok=w.sessionStorage.getItem('u2020Showedrand');}catch(e){}
    if(!tok){return send({ok:false,error:'topology token not found'},T());}
    var H={'roarand':tok,'X-Requested-With':'XMLHttpRequest','Content-Type':'application/json; charset=UTF-8','Accept':'application/json, text/javascript, */*; q=0.01'};
    var SEV={1:'Critical',2:'Major',3:'Minor',4:'Warning'};
    async function post(path,body){
      var r=await w.fetch(path,{method:'POST',headers:H,credentials:'include',body:JSON.stringify(body)});
      var t=await r.text();try{return JSON.parse(t);}catch(e){return {_raw:String(t).slice(0,300),_status:r.status};}
    }
    async function get(path){
      var r=await w.fetch(path,{headers:H,credentials:'include'});
      var t=await r.text();try{return JSON.parse(t);}catch(e){return {_raw:String(t).slice(0,300),_status:r.status};}
    }
    function parseRD(resp){try{var rd=(resp.contents||{}).resultData;return typeof rd==='string'?JSON.parse(rd):(rd||null);}catch(e){return null;}}
    async function childrenOf(objId){
      var c=await post('/rest/topowebsite/v1/commands?cmd=query.children.ne.info',{cmd:'query.children.ne.info',parameters:{objIds:[String(objId)]}});
      return parseRD(c)||[];
    }
    async function retargetNe(objId,kids,name){
      var self0=null;kids.forEach(function(k){if(String(k.objId)===String(objId))self0=k;});
      var isChild=(self0&&String(self0.nativeId||'').indexOf(',')!==-1)||(String(name||'').indexOf('@')!==-1);
      if(!isChild)return objId;
      var base=String(name||'').split('@').pop().trim();
      if(!base||base===String(name||''))return objId;
      var s=await post('/rest/topowebsite/v1/commands?cmd=search.topo.ne.subnet.link',{cmd:'search.topo.ne.subnet.link',parameters:{condition:base,limit:0,offset:0,topoId:'101',type:'ne',exactMatch:false}});
      var rd=parseRD(s),nes=(rd&&rd.data&&rd.data.ne)||[];
      for(var i=0;i<nes.length;i++){if(String(nes[i].name||'').indexOf('@')===-1)return nes[i].id;}
      return objId;
    }
    function alarmCondition(siteResId,rrus){
      var src={meDn:{value:[siteResId],operation:'in'}};
      if(rrus.length){src.nativeMoDn={value:rrus.map(function(r){return r.nativeId;}),meDnValue:rrus.map(function(r){return r.resId;}),operation:'inc'};}
      return JSON.stringify({specialAlarmStatus:{value:['0'],operation:'in'},alarmStatus:[13,11,12,10],alarmLevel:['CRITICAL','MAJOR','MINOR','WARNING'],alarmSource:src,orders:[{field:'ColClearedTime',order:1}]});
    }
    async function loadAlarms(siteResId,rrus){
      var q=await post('/rest/fmwebsite/v1/commands?_cmd=1102',{cmd:1102,parameters:{modelID:null,bspSessionId:'',showStatistic:false,additionalCondition:'{"alarmGroupId":{"operation":"in","value":[]},"soundInfoCond":[]}',timeMode:3,urlCondition:null,expression:'',autoRefresh:true,isScrollLock:false,condition:alarmCondition(siteResId,rrus)}});
      if(!q.parameters||!q.parameters.jobId){return {alarms:[],total:0,error:q.errorMsg||q._raw||'alarm query failed'};}
      var r3=await post('/rest/fmwebsite/v1/commands?_cmd=1103',{cmd:1103,parameters:{modelID:q.parameters.modelID,jobId:q.parameters.jobId,bspSessionId:'',from:1,to:500}});
      var data=((r3.parameters||{}).data)||[];
      var rows=data.slice(0,300).map(function(a){return {name:a.alarmName||'',severity:a.severity,severityLabel:SEV[a.severity]||('Sev '+a.severity),cleared:!!a.cleared,clearUtc:a.clearUtc||null,clearUser:a.clearUser||null,acked:!!a.acked,ackUtc:a.ackUtc||null,ackUser:a.ackUser||null,firstOccurUtc:a.firstOccurUtc||null,latestOccurUtc:a.latestOccurUtc||null,moi:a.moi||'',nativeMoDn:a.nativeMoDn||'',meName:a.meName||'',count:a.count||1,csn:a.csn,eventType:a.eventType||'',alarmId:a.alarmId||''};});
      return {alarms:rows,total:((r3.parameters||{}).total||rows.length)};
    }
    async function loadCells(neNumber){
      if(!neNumber)return {cells:[]};
      var ci=await get('/rest/omc/ne-mgr/v1/nes/NE='+neNumber+'/cellInfo');
      var rows=(ci.cellRowInfos||[]).map(function(c){var row=c.row||[];return {baseStation:row[0]||'',rat:row[1]||'',cellId:row[2]||'',name:row[3]||'',adminStatus:row[4]||'',activationStatus:row[5]||'',operatingStatus:row[6]||'',availabilityStatus:row[7]||'',information:row[8]||'',cellFdn:c.cellFdn||'',cellDn:c.cellDn||'',objectId:c.objectId,functions:c.cellFunctions||{}};});
      return {cells:rows,cellsTitle:ci.title||[],refreshFreq:ci.refreshFreq||null};
    }
    if(op==='status'){
      var si=d.getElementById('topo-main-search-input');
      out.ok=true;out.url=String(d.location.href||'').slice(0,220);out.hasSearchBox=!!si;out.roarand=String(tok).slice(0,10)+'...';
      try{var mi=JSON.parse(w.sessionStorage.getItem('MAE_userInfo')||'{}');out.user=mi.name||null;out.userId=mi.id||null;}catch(e){}
      var rp=d.getElementById('topo-right-panel-id');
      out.selected=rp?(rp.innerText||'').replace(/\s+/g,' ').trim().slice(0,120):null;
      return send(out,T());
    }
    if(op==='children'){out.ok=true;out.children=await childrenOf(o.objId);return send(out,T());}
    if(op==='search'){
      var s=await post('/rest/topowebsite/v1/commands?cmd=search.topo.ne.subnet.link',{cmd:'search.topo.ne.subnet.link',parameters:{condition:o.keyword,limit:0,offset:0,topoId:'101',type:'ne',exactMatch:false}});
      var rd=parseRD(s);
      if(!rd){out.error='search response unreadable';out.raw=JSON.stringify(s).slice(0,200);return send(out,T());}
      var nes=(rd.data||{}).ne||[];
      out.ok=true;out.amount=((rd.data||{}).amount||{}).ne||nes.length;
      out.results=nes.slice(0,80).map(function(x){return {id:x.id,name:x.name||'',type:x.type||'',ipAddr:x.ipAddr||'',isFiltered:!!x.isFiltered};});
      return send(out,T());
    }
    if(op==='site'||op==='alarms'){
      var objId=o.objId,siteName=o.name,kids=o.children;
      if(!kids||!kids.length)kids=await childrenOf(objId);
      var neId=await retargetNe(objId,kids,siteName);
      if(String(neId)!==String(objId)){objId=neId;siteName='';kids=await childrenOf(objId);}
      if(!kids||!kids.length){out.error='site not found (objId='+objId+')';return send(out,T());}
      out.kids=kids;
      var self=null,rrus=[];
      kids.forEach(function(k){if(String(k.objId)===String(objId))self=k;else rrus.push(k);});
      if(!self){for(var i=kids.length-1;i>=0;i--){if(!/RRU=/.test(kids[i].nativeId||'')){self=kids[i];break;}}}
      if(!self)self={objId:objId,nativeId:'',resId:''};
      var m=/NE=(\d+)/.exec(self.nativeId||'');
      out.ok=true;
      out.site={objId:objId,nativeNe:self.nativeId||'',resId:self.resId||'',neNumber:m?m[1]:'',rruCount:rrus.length,name:siteName};
      out.children=rrus.map(function(r){return {objId:r.objId,nativeId:r.nativeId,resId:r.resId};});
      if(!self.resId){out.error='site resId missing';return send(out,T());}
      var al=await loadAlarms(self.resId,rrus);
      out.alarms=al.alarms||[];out.alarmTotal=al.total||0;
      if(al.error)out.alarmError=al.error;
      if(op==='site'){
        var cl=await loadCells(m?m[1]:'');
        out.cells=cl.cells||[];out.cellsTitle=cl.cellsTitle||[];out.refreshFreq=cl.refreshFreq||null;
      }
      return send(out,T());
    }
    out.error='unknown op: '+op;
    return send(out,T());
  }

  function bulkData(n,seed){
    n=Math.max(0,Math.min(24000,n|0)); seed=(seed>>>0)||1;
    var s='',x=seed;
    for(var i=0;i<n;i++){x=(Math.imul(x,1103515245)+12345)>>>0;s+=String.fromCharCode(33+(x%90));}
    var sum=0;
    for(var j=0;j<s.length;j++)sum=(Math.imul(sum,31)+s.charCodeAt(j))>>>0;
    return {s:s,sum:sum,seed:seed};
  }

  window.__VDI={ver:VER,send:send,framesFor:framesFor,mml:mml,topo:topo,close:close,voltageOf:voltageOf,
    data:bulkData,
    echo:function(n,seed,tid){
      var d=bulkData(n,seed);
      return send({ok:true,echo:d.s,len:d.s.length,sum:d.sum,seed:d.seed},{tid:tid});
    },
    ping:function(tid){return send({ok:true,agent:VER,ts:Date.now()},{tid:tid});}};
  try{localStorage.__vdi_agent='('+arguments.callee.toString()+')()';}catch(e){}
  return 'VDI agent v'+VER;
})()
