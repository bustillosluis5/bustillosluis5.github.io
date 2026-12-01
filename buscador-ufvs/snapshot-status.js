'use strict';
(async()=>{
  const note=document.getElementById('snapshot-status');
  if(!note) return;
  try{
    const response=await fetch('data/status.json?check='+Date.now(),{cache:'no-store'});
    if(!response.ok) throw new Error('metadata');
    const data=await response.json();
    const time=new Date(data.checkedAt);
    if(!Number.isFinite(time.getTime())) throw new Error('date');
    const age=Date.now()-time.getTime();
    const stale=age>48*60*60*1000 || data.syncWarning === true;
    note.textContent=`${stale?'La sincronización está demorada. ':''}Última consulta al BCB: ${time.toLocaleString('es-BO',{timeZone:'America/La_Paz',dateStyle:'short',timeStyle:'short'})} (Bolivia). Sincronización programada cada hora; puede retrasarse. «Actualizar» consulta la última copia disponible en este sitio.`;
    if(stale)note.classList.add('delayed');
  }catch{
    note.textContent='No pudimos verificar cuándo se sincronizaron las tablas. Revisa tu conexión. La fuente oficial sigue disponible en el enlace del BCB.';
    note.classList.add('delayed');
  }
})();
