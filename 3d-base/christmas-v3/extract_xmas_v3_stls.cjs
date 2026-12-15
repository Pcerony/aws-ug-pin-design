const fs=require('fs'), assert=require('node:assert/strict');
const root='/Users/heisei/.codex/worktrees/pin-stage-publish-20261010/';
const THREE=require(root+'assets/vendor/badge-three-0.128.0.min.js');
const document={getElementById:()=>({classList:{toggle(){}}})};
const out=__dirname+'/raw_stls/';
fs.mkdirSync(out,{recursive:true});
const source=fs.readFileSync(root+'base-studio.html','utf8').split('<script>')[1].split('function download(')[0];
function extract(v3){
  const meta=[], counts={};
  let code=source.replace('result.push(seat,...pieces)',`
    meta.push({seed,kind,x,y_stl:-z,r,h,yaw_rad:pieces[0].userData.yaw,seat_top_local:snowSeat});
    result.push(seat,...pieces)`).replace('{x,z,kind,batch,bed:', '{x,z,kind,batch,yaw,bed:');
  if(v3){
    const a=code.indexOf('function clipAgainstHouse'),b=code.indexOf('\n}',code.indexOf('function wallEnvelopes'));
    assert(a>0&&b>a);
    code=code.slice(0,a)+code.slice(a,b).replaceAll('state.H-3.5','state.H-5.4')
      .replace('-seat*sin+2.5','+.40*sin+2.35')+code.slice(b);
    // Freeze the original placement before the new ear cutouts. Python cuts
    // intersecting seats and tests the seated props against the actual roof.
    code=code.replace('if(!meshFits(seat))','if(!v3&&!meshFits(seat))')
      .replace('return clearRoof(m)&&meshFits(m);','return v3 || (clearRoof(m)&&meshFits(m));')
      .replace('drift,true,meshFits,.3','drift,true,seed>=8000?()=>true:meshFits,.3')
      .replace('const occupied=[];',`
        // Let the final solid trim the gable ears across the end banks.
        let serial=8000;
        for(const side of [-1,1]){
          for(const z of [-16,-8,0,8,16])
            assert(bank(side*22,z,7,8,3.1+rand(serial),.15,serial++));
          for(const x of [-21,-13,-5,3,11,19,24])
            assert(bank(x,side*27,8,7,2.8+rand(serial),-.1,serial++));
        }
        const occupied=[];`);
  }
  eval(code+`
    scene=new THREE.Scene(); terrainMaterial=metal=clipMetal=new THREE.MeshBasicMaterial();
    updateVisibility=syncStatus=()=>{};
    if(v3) [walls[0].z,walls[1].z,walls[2].x,walls[3].x]=[21.2,-21.2,16.2,-16.2];
    pinTemplate=makePins();
    Object.assign(state,{theme:2,puzzle:false,dual:false});
    assemble();
    assert.equal(state.H,7);
    function write(key,items){
      const group=new THREE.Group();
      items.forEach(o=>group.add(o.clone()));
      const data=Buffer.from(binarySTL(group,group.children));
      counts[key]=items.map(o=>(o.geometry.index||o.geometry.attributes.position).count/3);
      assert(data.length>84);
      fs.writeFileSync(out+'xmas_'+key+'.stl',data);
    }
    if(v3){
      for(const type of ['Drift','Seat'])write('snow_'+type.toLowerCase()+'s',printParts.filter(o=>o.name==='Snow '+type));
      for(const k of ['tree','gift','gold','snowman','stand'])fs.writeFileSync(out+'xmas_'+k+'.stl',Buffer.from(printBatch(k)));
      const roof=makeRoof(),items=[];
      roof.traverse(o=>{if(o.isMesh&&!o.userData.pinFace)items.push(o)});
      assert.equal(items.length,25);
      fs.writeFileSync(out+'xmas_roof.stl',Buffer.from(binarySTL(roof,items)));
      counts.roof=items.map(o=>(o.geometry.index||o.geometry.attributes.position).count/3);
      assert.equal(counts.snow_seats.length,8);
      console.log(counts.snow_drifts.length,'drifts');
      fs.writeFileSync(out+'counts.json',JSON.stringify(counts));
    }else{
      const web=makePins(),items=[];
      web.children.slice(0,4).forEach(w=>w.traverse(o=>{if(o.userData.pinBody)items.push(o)}));
      fs.writeFileSync(out+'xmas_web_walls.stl',Buffer.from(binarySTL(web,items)));
    }
  `);
  return meta;
}
const original=extract(false),meta=extract(true);
console.table(meta);
assert.deepEqual(meta.map(p=>p.seed),[901,411,412,413,501,902,903,414]);
assert.deepEqual(meta,original);
fs.writeFileSync(out+'props_meta.json',JSON.stringify(meta,null,2));
