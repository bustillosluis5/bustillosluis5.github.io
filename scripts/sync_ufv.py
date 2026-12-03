"""Download only official BCB ODS tables and publish verified metadata."""
import argparse
from pathlib import Path
from urllib.request import Request, urlopen
from datetime import datetime, timezone, date
from io import BytesIO
import calendar
import hashlib
import json
import re
import time
import zipfile
import xml.etree.ElementTree as ET

MAX_BYTES = 2_000_000
NS = '{urn:oasis:names:tc:opendocument:xmlns:table:1.0}'

def source_url(year):
    return f'https://www.bcb.gob.bo/librerias/indicadores/ufv/anualods.php?gestion={year}'

def verify(payload, year):
    if len(payload) > MAX_BYTES:
        raise ValueError('Tabla demasiado grande')
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        entry = archive.getinfo('content.xml')
        if entry.file_size > 5_000_000:
            raise ValueError('XML demasiado grande')
        xml = archive.read(entry)
    root = ET.fromstring(xml)
    if f'AÑO {year}' not in ''.join(root.itertext()):
        raise ValueError('La tabla no coincide con el año')
    header = False
    values = {}
    for row in root.iter(NS + 'table-row'):
        cells = []
        for cell in row:
            if cell.tag not in [NS+'table-cell', NS+'covered-table-cell']:
                continue
            repeat = min(13-len(cells), int(cell.get(NS+'number-columns-repeated','1')))
            cells += [''.join(cell.itertext()).strip()] * max(0, repeat)
        if len(cells) == 13 and cells[0] == 'DIAS' and cells[1] == 'ENERO' and cells[12] == 'DICIEMBRE':
            header = True
            continue
        if not header or len(cells) != 13 or not cells[0].isdigit():
            continue
        day = int(cells[0])
        for month in range(1,13):
            value = re.search(r'(\d+[,.]\d{5})',cells[month])
            if value and 1 <= day <= calendar.monthrange(year,month)[1] and float(value[0].replace(',','.')) > 0:
                values[date(year,month,day).isoformat()] = value[0].replace(',','.')
    dates = list(values)
    if not dates:
        raise ValueError('No se encontraron valores diarios válidos')
    return {'firstDate':min(dates),'lastDate':max(dates),'rows':len(dates),'values':values}

def sync_year(output, year):
    with urlopen(Request(source_url(year), headers={'User-Agent':'AppsBustillos-UFV-Sync/1.0'}),timeout=40) as response:
        if response.url != source_url(year):
            raise ValueError('La fuente redirigió la consulta')
        payload = response.read(MAX_BYTES + 1)
    coverage = verify(payload,year)
    meta = {'year':year,'sourceUrl':source_url(year),'fetchedAt':datetime.now(timezone.utc).isoformat(),
            'sha256':hashlib.sha256(payload).hexdigest(),**coverage}
    output.mkdir(parents=True,exist_ok=True)
    (output/f'{year}.ods').write_bytes(payload)
    (output/f'{year}.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2)+'\n')
    print(f'{year}: {coverage["rows"]} valores, hasta {coverage["lastDate"]}',flush=True)
    return meta

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--bootstrap',action='store_true')
    parser.add_argument('--allow-stored',action='store_true')
    args=parser.parse_args()
    current=datetime.now(timezone.utc).year
    years=range(2001,current+1)
    sync_warning=False
    for year in years:
        old=args.output/f'{year}.ods'
        old_meta=args.output/f'{year}.json'
        if year < current and old.exists() and old_meta.exists():
            try:
                coverage=verify(old.read_bytes(),year)
                saved=json.loads(old_meta.read_text())
                if saved['sha256']==hashlib.sha256(old.read_bytes()).hexdigest() and coverage['lastDate']==f'{year}-12-31' and isinstance(saved.get('values'),dict):
                    print(f'{year}: tabla verificada conservada',flush=True)
                    continue
            except Exception:
                pass
        try:
            sync_year(args.output,year)
        except Exception:
            time.sleep(2)
            try:
                sync_year(args.output,year)
            except Exception:
                if not args.allow_stored or not old.exists() or not old_meta.exists():
                    raise
                verify(old.read_bytes(),year)
                saved=json.loads(old_meta.read_text())
                age=datetime.now(timezone.utc)-datetime.fromisoformat(saved['fetchedAt'])
                if saved['sha256']!=hashlib.sha256(old.read_bytes()).hexdigest() or (year==current and age.total_seconds()>48*3600):
                    raise
                sync_warning=True
                print(f'::warning::No se pudo actualizar {year}; se conserva la tabla verificada con su fecha original.',flush=True)
    if datetime.now(timezone.utc).month == 12:
        try:
            sync_year(args.output,current+1)
        except Exception as error:
            # The next year's table may not have been published. Keep prior valid data.
            print(f'{current+1}: todavía no disponible ({type(error).__name__})',flush=True)
    metadata=[json.loads(p.read_text()) for p in args.output.glob('*.json') if p.name!='status.json']
    current_meta=next(item for item in metadata if item['year']==current)
    status={'checkedAt':current_meta['fetchedAt'],'lastPublishedDate':max(item['lastDate'] for item in metadata),
            'years':sorted(item['year'] for item in metadata),'sourceUrl':'https://www.bcb.gob.bo/?q=servicios/ufv/datos_estadisticos',
            'scheduledInterval':'hourly','syncWarning':sync_warning}
    (args.output/'status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2)+'\n')

if __name__=='__main__':
    main()
