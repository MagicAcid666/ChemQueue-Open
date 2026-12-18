"""Offline examples exercise the same view and review APIs used by the UI."""
import importlib.util
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'chemqueue'))
import conform
import review
import review_wave
import wavepath


class TeachingModels(unittest.TestCase):
    def setUp(self):
        self.s=SimpleNamespace(app=SimpleNamespace(demo=True),stopped=threading.Event())
        self.s.wave=SimpleNamespace(s=self.s)
        self.s.wave.path=wavepath.WavePath(self.s.wave)

    @unittest.skipUnless(importlib.util.find_spec('numpy'), 'Conformer fitting requires NumPy')
    def test_butane_equivalence(self):
        rows=conform.handle(self.s,'cfExample',{})
        self.assertEqual(len(rows),6)
        for item in rows:
            self.assertEqual([a[0] for a in item['atoms']],['C']*4+['H']*10)
            self.assertEqual(item['source']['origin'],'教学示例')
        result=conform.handle(self.s,'cfCheck',dict(data=json.dumps(dict(items=rows))))
        self.assertTrue(result['record']['simulated'])
        pairs={(p['a'],p['b']):p['status'] for p in result['pairs']}
        self.assertEqual(pairs,{(0,1):'candidate',(0,2):'different',(1,2):'different',(3,4):'candidate'})
        self.assertFalse(result['issue'])

    def test_exchange_coordinates_and_charges(self):
        model=self.s.wave.path.handle('wpExample',{})
        self.assertTrue(model['synthetic'])
        self.assertFalse(model['confirmed'])
        self.assertEqual(model['rmsd'][1],0)
        self.assertEqual([m['role'] for m in model['sources']],list(wavepath.ROLES))
        charges=[row['values'] for row in model['series'] if row['kind']=='charge']
        for values in zip(*charges):
            self.assertEqual(len(values),6)
            self.assertAlmostEqual(sum(values),-1)
        forming,breaking=[row for row in model['series'] if row['kind']=='bond']
        self.assertEqual(forming['distance'],breaking['distance'][::-1])
        self.assertLess(forming['distance'][2],forming['distance'][0])
        self.assertGreater(forming['values'][2],forming['values'][0])
        with self.assertRaises(ValueError):
            review_wave.build(model,example=False)

    def test_demo_review_does_not_claim_real_work(self):
        tool=review.Review(self.s)
        self.addCleanup(tool.close)
        info=tool.handle('reviewPlan',dict(kind='wave',job='sample'))
        self.assertTrue(info['example'])
        self.assertIn('教学示例',info['summary'][0]['value'])
        self.assertNotIn('计算文件指纹',[x['title'].split(' · ')[0] for x in info['tables']])
        self.assertIn('教学数据',tool.plan['files']['index.html'].decode('utf-8'))
        self.assertEqual(len(tool.plan['choices']),3)
        for xyz in tool.plan['choices']:
            self.assertIn(b'synthetic teaching model',xyz['src'])


if __name__=='__main__':
    unittest.main()
