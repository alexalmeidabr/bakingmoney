function dom() {
 const document={listeners:{},activeElement:null};
 class Element {
  constructor(tag){this.ownerDocument=document;this.tagName=tag;this.children=[];this.parent=null;this.attrs={};this.dataset={};this.listeners={};this.className='';this.value='';this.ownText='';this.hidden=false;this.disabled=false;this.scrollLeft=0;this.scrollTop=0;this.clientLeft=1;this.clientTop=1;this.clientWidth=600;this.clientHeight=400;this.captured=null;}
  get textContent(){return this.ownText+this.children.map(n=>n.textContent).join('');}
  get childElementCount(){return this.children.filter(n=>n.tagName!=='#text').length;}
  set textContent(value){this.ownText=String(value);this.children=[];}
  get isConnected(){return this===document.body||Boolean(this.parent?.isConnected);}
  append(...nodes){for(let node of nodes){if(typeof node==='string'){const text=new Element('#text');text.textContent=node;node=text;}node.parent=this;if(this.tagName==='select'&&!this.children.length)this.value=node.value;this.children.push(node);}}
  appendChild(node){this.append(node);return node;}
  replaceChildren(...nodes){this.children.forEach(n=>n.parent=null);this.children=[];this.ownText='';this.append(...nodes);}
  remove(){if(this.parent){this.parent.children=this.parent.children.filter(n=>n!==this);this.parent=null;}}
  setAttribute(name,value){this.attrs[name]=String(value);}
  getAttribute(name){return this.attrs[name];}
  removeAttribute(name){delete this.attrs[name];}
  addEventListener(name,fn){(this.listeners[name]??=[]).push(fn);}
  removeEventListener(name,fn){this.listeners[name]=(this.listeners[name]||[]).filter(f=>f!==fn);}
  dispatch(name,event={preventDefault(){}}){for(const fn of this.listeners[name]||[])fn(event);}
  click(){if(!this.disabled){document.activeElement=this;this.dispatch('click');}}
  focus(){document.activeElement=this;}
  getBoundingClientRect(){return {left:0,top:0,width:0,height:0};}
  closest(selector){return selector.split(',').some(s=>s.trim()===this.tagName||s.trim().startsWith('.')&&this.className.split(' ').includes(s.trim().slice(1))||s.trim()==='[role="button"]'&&this.attrs.role==='button'||s.trim()==='[contenteditable]'&&'contenteditable' in this.attrs)?this:this.parent?.closest(selector)||null;}
  setPointerCapture(id){this.captured=id;}
  hasPointerCapture(id){return this.captured===id;}
  releasePointerCapture(id){if(this.captured===id){this.captured=null;this.dispatch('lostpointercapture',{pointerId:id});}}
  setCustomValidity(message){this.validationMessage=message;}
  reportValidity(){return !this.validationMessage;}
  showModal(){this.open=true;}
  close(){this.open=false;this.dispatch('close');}
  get classList(){return {contains:n=>this.className.split(' ').includes(n),add:n=>this.className+=' '+n,
   remove:n=>this.className=this.className.split(' ').filter(x=>x!==n).join(' '),
   toggle:(n,on)=>{if(on===undefined)on=!this.className.split(' ').includes(n);this.className=this.className.split(' ').filter(x=>x!==n).join(' ');if(on)this.className+=' '+n;return on;}};}
  querySelectorAll(selector){const match=n=>selector==='*'||(selector[0]==='.'?n.className.split(' ').includes(selector.slice(1)):n.tagName===selector);
   return this.children.flatMap(n=>[...(match(n)?[n]:[]),...n.querySelectorAll(selector)]);}
  querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
 }
 document.createElement=tag=>new Element(tag);document.body=new Element('body');
 document.addEventListener=(name,fn)=>{(document.listeners[name]??=[]).push(fn);};
 document.removeEventListener=(name,fn)=>{document.listeners[name]=(document.listeners[name]||[]).filter(f=>f!==fn);};
 document.createElementNS=(_,tag)=>new Element(tag);
 document.getElementById=id=>[document.body,...document.body.querySelectorAll('*')].find(n=>n.id===id)||null;
 const host=new Element('div');document.body.append(host);
 return {document,host};
}
module.exports={dom,settle:()=>new Promise(resolve=>setImmediate(resolve))};
