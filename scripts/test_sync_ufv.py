from pathlib import Path
import importlib.util
import unittest
spec=importlib.util.spec_from_file_location('sync_ufv',Path(__file__).with_name('sync_ufv.py'))
sync=importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)
class IntegrityTest(unittest.TestCase):
    def setUp(self):
        self.path=Path(__file__).resolve().parents[1]/'buscador-ufvs'/'data'/'2020.ods'
        self.payload=self.path.read_bytes()
        self.coverage=sync.verify(self.payload,2020)
        self.meta={'year':2020,'sourceUrl':sync.source_url(2020),
                   'fetchedAt':'2026-12-01T14:00:00+00:00',
                   'sha256':sync.hashlib.sha256(self.payload).hexdigest(),**self.coverage}
    def test_every_date_and_five_decimals_match_original(self):
        self.assertEqual(sync.verify_pair(self.payload,self.meta,2020)['values']['2020-12-19'],'2.35935')
        wrong={**self.meta,'values':{**self.meta['values'],'2020-12-19':'2.35936'}}
        with self.assertRaises(ValueError): sync.verify_pair(self.payload,wrong,2020)
    def test_rejects_wrong_hash_coverage_and_source(self):
        for field,value in [('sha256','0'*64),('rows',1),('sourceUrl','https://example.com'),('fetchedAt','2099-01-01T00:00:00+00:00')]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                sync.verify_pair(self.payload,{**self.meta,field:value},2020)
    def mutate_xml(self,callback):
        import zipfile,io
        out=io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(self.payload)) as src,zipfile.ZipFile(out,'w') as dest:
            for item in src.infolist():
                raw=src.read(item.filename)
                dest.writestr(item,callback(raw) if item.filename=='content.xml' else raw)
        return out.getvalue()
    def test_duplicate_day_rejected(self):
        def duplicate(raw):
            root=sync.ET.fromstring(raw)
            for parent in root.iter():
                for row in list(parent):
                    cells=list(row)
                    if row.tag==sync.NS+'table-row' and cells and ''.join(cells[0].itertext()).strip()=='19':
                        parent.append(sync.ET.fromstring(sync.ET.tostring(row)))
                        return sync.ET.tostring(root)
            self.fail('fixture missing row')
        with self.assertRaises(ValueError): sync.verify(self.mutate_xml(duplicate),2020)
    def test_gap_rejected(self):
        def remove(raw):
            root=sync.ET.fromstring(raw)
            for parent in root.iter():
                for row in list(parent):
                    cells=list(row)
                    if row.tag==sync.NS+'table-row' and cells and ''.join(cells[0].itertext()).strip()=='19':
                        parent.remove(row)
                        return sync.ET.tostring(root)
            self.fail('fixture missing row')
        with self.assertRaises(ValueError): sync.verify(self.mutate_xml(remove),2020)
    def test_changed_value_requires_second_download_and_preserves_last_copy(self):
        import tempfile,json
        from unittest.mock import patch
        changed={**self.coverage,'values':{**self.coverage['values'],'2020-12-19':'2.35936'}}
        with tempfile.TemporaryDirectory() as folder:
            dest=Path(folder)
            (dest/'2020.ods').write_bytes(self.payload)
            (dest/'2020.json').write_text(json.dumps(self.meta))
            with patch.object(sync,'fetch',return_value=self.payload),patch.object(sync,'verify',side_effect=[self.coverage,changed,self.coverage]):
                with self.assertRaises(ValueError): sync.sync_year(dest,2020)
            self.assertEqual((dest/'2020.ods').read_bytes(),self.payload)
            self.assertEqual(json.loads((dest/'2020.json').read_text()),self.meta)
    def test_removed_dates_are_detected(self):
        self.assertEqual(sync.changes({'2020-01-01':'2.12345'},{}),{'2020-01-01':{'previous':'2.12345','current':None}})
    def test_confirmed_correction_is_audited(self):
        import tempfile,json
        from unittest.mock import patch
        modified=self.mutate_xml(lambda raw:raw.replace(b'2,35935',b'2,35936'))
        self.assertNotEqual(modified,self.payload)
        with tempfile.TemporaryDirectory() as folder:
            dest=Path(folder)
            (dest/'2020.ods').write_bytes(self.payload)
            (dest/'2020.json').write_text(json.dumps(self.meta))
            with patch.object(sync,'fetch',return_value=modified) as get:
                sync.sync_year(dest,2020)
            self.assertEqual(get.call_count,2)
            audit=json.loads((dest/'2020-revisions.json').read_text())
            self.assertEqual(audit[0]['changes']['2020-12-19'],{'previous':'2.35935','current':'2.35936'})
            sync.audit_directory(dest)
    def test_publication_mismatch_fails_verification(self):
        import tempfile,json
        from unittest.mock import patch
        wrong={**self.meta,'values':{**self.meta['values'],'2020-12-19':'2.35936'}}
        with tempfile.TemporaryDirectory() as folder:
            dest=Path(folder)
            (dest/'2020.ods').write_bytes(self.payload)
            (dest/'2020.json').write_text(json.dumps(self.meta))
            with patch.object(sync,'fetch',side_effect=[json.dumps(wrong).encode(),self.payload]):
                with self.assertRaises(ValueError):sync.verify_public(dest)
