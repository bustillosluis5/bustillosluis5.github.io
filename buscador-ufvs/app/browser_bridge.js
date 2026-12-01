'use strict';
window.ufvBrowser = Object.freeze({
  openSource(url) {
    if (url !== 'https://www.bcb.gob.bo/?q=servicios/ufv/datos_estadisticos') throw new Error('Fuente no permitida');
    const link = document.createElement('a');
    link.href = url; link.target = '_blank'; link.rel = 'noopener noreferrer';
    document.body.append(link); link.click(); link.remove();
  },
  download(bytes, filename, mime) {
    const url = URL.createObjectURL(new Blob([bytes], {type: mime}));
    const link = document.createElement('a');
    link.href = url; link.download = filename.replace(/[^a-zA-Z0-9._-]/g, '_');
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }
});
