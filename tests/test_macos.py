"""Offline macOS bridge checks. No real file picker or server connection."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'chemqueue'))
import backup
import mac_dialogs
import native
import review
import waves
import ester_local


class MacFiles(unittest.TestCase):
    def test_picker_names_are_data(self):
        folder=str(Path.cwd().resolve())
        filename='study "A" & 中文.log'
        with patch.object(mac_dialogs.subprocess,'run',return_value=SimpleNamespace(stdout=json.dumps([folder]))) as run:
            self.assertEqual(mac_dialogs.choose('save',initial=folder,name=filename),folder)
            args=run.call_args.args[0]
            self.assertEqual(args[:4],['/usr/bin/osascript','-l','JavaScript','-e'])
            self.assertNotIn(filename,args[4])
            self.assertEqual(json.loads(args[-1])['name'],filename)

    def test_cancel_and_invalid_output(self):
        with patch.object(mac_dialogs.subprocess,'run') as run:
            run.return_value.stdout='[]'
            self.assertEqual(mac_dialogs.choose('files'),())
            self.assertEqual(mac_dialogs.choose('file'),'')
            run.return_value.stdout='["relative"]'
            with self.assertRaises(ValueError):
                mac_dialogs.choose('folder')

    def test_mac_routes_do_not_open_tk_in_worker_threads(self):
        with patch.object(sys,'platform','darwin'),patch.object(mac_dialogs,'choose',return_value='') as pick:
            native.choose_folder('')
            backup._choose(True)
            backup._choose(False)
            review._pick(True)
            review._pick(False)
            waves._pick()
            ester_local._pick()
            self.assertEqual([c.args[0] for c in pick.call_args_list],
                             ['folder','folder','file','files','file','file','file'])
