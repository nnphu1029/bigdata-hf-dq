import {FileBlob,PresentationFile} from '@oai/artifact-tool';
import fs from 'node:fs';
const {makeSpeakerNotesParagraphs}=await import(process.env.SK+'/container_tools/artifact_tool_utils.mjs');
const [pages,images]=JSON.parse(fs.readFileSync(process.argv[2]));
const data=JSON.parse(fs.readFileSync(process.argv[3])).slides;
const p=await PresentationFile.importPptx(await FileBlob.load(process.argv[4]));
const original=await p.inspect({select:'$.slides[*]',include:['id','index','layout','elements.name','elements.text']});
const mapping=[1,2,3,4,5,10,6,7,13,14,19,25,9,26,27,28,29,30,32,31,33,23,24,34,8,12];
const replace=new Set([4,5,6,7,9,13,14,15,16,17,18,19,21]);
for(const r of original.records.slice().reverse())if(!mapping.includes(r.index+1))p.delete(r.id);
p.slides.reorder(mapping.map(i=>original.records[i-1].id));
const xy=([left,top,width,height])=>({left,top,width,height});
const font='Inter',off={style:'solid',fill:'none',width:0};
const pts=x=>Math.round(x*1.5)/2+'pt';
const style=q=>({typeface:font,fontSize:pts(q.size),bold:q.bold,alignment:q.align,color:'#'+q.color,verticalAlignment:'middle',wrap:'square',autoFit:'none',insets:{top:0,left:0,bottom:0,right:0}});
function table(s,q){
 const [left,top,width,height]=q.box,rows=q.rows.length,columns=q.widths.length;
 const t=s.tables.add({rows,columns,left,top,width,height,values:q.rows,columnWidths:q.widths.map(w=>width*w)});
 t.styleOptions={headerRow:false,bandedRows:false,firstColumn:false};t.borders.assign({style:'solid',fill:'#FFFFFF',width:2});
 for(let i=0;i<rows;i++){t.rows[i].height=height/rows;
 for(let j=0;j<columns;j++){
 const c=t.getCell(i,j),em=i===q.highlight;
 c.fill=i===0?'#173E68':em?'#DCF3EE':i%2?'#EFF4FA':'#F8FAFC';
 c.margins={left:13,right:13,top:2,bottom:2};c.anchor='center';
 c.text.style={typeface:font,fontSize:(i?17.5:16)+'pt',color:i?(em?'#00665F':'#152C44'):'#FFFFFF',bold:!i||em,alignment:q.align[j],verticalAlignment:'middle'};
 }}}
const snapshot=await p.inspect({select:'$.slides[*]',include:['id','index','elements.id','elements.name','elements.kind']});
for(const [idx,d] of pages.entries()){
 const n=idx+1,s=p.slides.items[idx],old=snapshot.records[idx],rebuild=replace.has(n);
 if(rebuild)for(const e of old.elements)p.delete(e.id);
 const src=data[idx],sources=[src.source,src.ref].filter(Boolean);
 const cues=[src.notes];
 if(src.kind==='modules')cues.push(...src.parts.map(a=>a.notes));
 s.speakerNotes.text=makeSpeakerNotesParagraphs({cues,sources});
 s.background.fill='#'+d.background;
 const shapes=[...s.shapes.items],pics=[...s.images.items];
 for(const q of d.parts){
  if(q.type==='table'){table(s,q);continue}
  if(q.type==='image'){
   const im=pics.shift();
   if(im){im.frame=xy(q.box);continue}
   s.images.add({blob:Buffer.from(images[q.key],'base64'),contentType:'image/png',alt:q.alt,fit:'contain',position:xy(q.box)});continue
  }
  // The original UET band is the background for the title and logo.
  const k=shapes.findIndex(e=>q.type==='rect'?e.name==='Rectangle 1':e.name===q.role);
  const e=k<0?s.shapes.add({geometry:q.type==='rect'?'rect':'textbox',name:q.role||'UET header',position:xy(q.box),line:off,fill:q.type==='rect'?'#'+q.color:'none'}):shapes.splice(k,1)[0];
  e.position=xy(q.box);
  if(q.type==='rect')continue;
  if(q.role==='Title'&&d.kind!=='chapter'&&q.value.length>40)q.size=34;
  if(q.role==='Number'){e.text=q.value;e.text.style=style(q);continue}
  e.text=q.value;e.text.style=style(q)
 }
 if(pics.length||shapes.length)throw Error('Unexpected elements '+n+' '+shapes.map(e=>e.name).join(',')+' images:'+pics.length)
}
await (await PresentationFile.exportPptx(p)).save(process.argv[5]);
