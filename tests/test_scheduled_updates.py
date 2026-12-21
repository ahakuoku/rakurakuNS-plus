"""Exercise update functions without starting Tk, Discord or a real server."""
import ast
import datetime
import os
from pathlib import Path
import shutil
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


MAIN = Path(__file__).resolve().parents[1] / 'src' / 'main.py'


class ScheduledUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.server = self.root / 'server'
        self.server.mkdir()
        self.body = self.server / 'simutrans.exe'
        self.body.write_bytes(b'old executable')
        self.source = self.root / 'new-pak'
        self.make_pak(self.source, b'new pak')
        self.new_body = self.root / 'update.exe'
        self.new_body.write_bytes(b'new executable')
        names = {'execute_scheduled_update', 'get_update_pak_target', 'replace_update_files'}
        tree = ast.parse(MAIN.read_text(encoding='utf-8-sig'))
        functions = ast.Module(
            body=[node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names],
            type_ignores=[],
        )
        self.clock = SimpleNamespace(sleep=Mock())
        self.env = {
            'os': os, 'shutil': shutil, 'time': self.clock, 'datetime': datetime,
            'server_folder_path': str(self.server), 'server_path': str(self.body),
            'config': SimpleNamespace(server_name=self.body.name),
            't': lambda key, **kwargs: key,
            'print_gui_log': Mock(), 'server_stop': Mock(),
            'get_pid': Mock(return_value=None),
            'app': SimpleNamespace(after=Mock(), set_manual_restart_mode=Mock(),
                                   master=SimpleNamespace(after=Mock(), destroy=Mock())),
            'start_code': 1,
        }
        exec(compile(functions, str(MAIN), 'exec'), self.env)
        window = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                      and node.name == 'update_schedule_window')
        methods = ast.Module(body=[node for node in window.body if isinstance(node, ast.FunctionDef)
                                   and node.name in {'update_now', 'validate_update_inputs'}], type_ignores=[])
        exec(compile(methods, str(MAIN), 'exec'), self.env)

    def make_pak(self, folder, content=b'old pak'):
        folder.mkdir(parents=True)
        (folder / 'ground.Outside.pak').write_bytes(content)

    def configure_pak(self, value):
        (self.server / 'config').mkdir(exist_ok=True)
        (self.server / 'config' / 'simuconf.tab').write_text(
            '#pak_file_path = ignored/\npak_file_path = ' + value + ' # comment\n',
            encoding='utf-8-sig',
        )

    def item(self, **kwargs):
        return dict(when=datetime.datetime.now(), body=str(self.new_body),
                    pak=None, backup=1, restart_server=1, **kwargs)

    def test_gui_can_update_without_reservation_or_valid_schedule_time(self):
        self.check_gui_update(None)

    def test_gui_uses_current_selection_and_cancels_unrelated_reservation(self):
        self.check_gui_update(self.item(), consumes=True)

    def test_gui_consumes_matching_reservation_only_after_confirmation(self):
        reservation = dict(self.item(), body=None, pak=str(self.source))
        self.check_gui_update(reservation, confirm=False)
        self.check_gui_update(reservation, consumes=True)

    def check_gui_update(self, reservation, confirm=True, consumes=False):
        thread = Mock()
        persist = Mock()
        showinfo = Mock()
        self.env.update(
            threading=SimpleNamespace(Thread=thread), scheduled_updates=reservation,
            scheduled_updates_lock=threading.Lock(), persist_runtime_state=persist,
            messagebox=SimpleNamespace(askyesno=Mock(return_value=confirm), showinfo=showinfo),
        )
        window = SimpleNamespace(
            master=object(), body_var=Mock(**{'get.return_value': 0}),
            pak_var=Mock(**{'get.return_value': 1}), pak_path=Mock(**{'get.return_value': str(self.source)}),
            backup_var=Mock(**{'get.return_value': 0}), restart_server_var=Mock(**{'get.return_value': 0}),
            close_window=Mock(),
        )
        window.validate_update_inputs = lambda: self.env['validate_update_inputs'](window)
        self.env['update_now'](window)
        showinfo.assert_not_called()
        self.assertIs(self.env['scheduled_updates'], None if consumes else reservation)
        self.assertEqual(persist.call_count, int(consumes))
        if confirm:
            item = {'body': None, 'pak': str(self.source), 'backup': 0, 'restart_server': 0}
            thread.assert_called_once_with(target=self.env['execute_scheduled_update'], args=(item,), daemon=True)
            thread.return_value.start.assert_called_once()
            window.close_window.assert_called_once()
        else:
            thread.assert_not_called()
            window.close_window.assert_not_called()

    def test_updates_real_pak_folder_and_executable(self):
        target = self.server / 'pak128.japan'
        self.make_pak(target)
        (self.source / 'text').mkdir()
        (self.source / 'text' / 'ja.tab').write_bytes(b'new translation')
        (target / 'text').mkdir()
        (target / 'text' / 'old.tab').write_bytes(b'old translation')
        self.env['replace_update_files'](str(self.new_body), str(self.source))
        self.assertEqual(self.body.read_bytes(), b'new executable')
        self.assertEqual((target / 'ground.Outside.pak').read_bytes(), b'new pak')
        self.assertEqual((target / 'text' / 'ja.tab').read_bytes(), b'new translation')
        self.assertFalse((target / 'text' / 'old.tab').exists())
        self.assertFalse((self.server / 'pakset').exists())

    def test_multiple_paksets_fail_even_with_configuration(self):
        self.make_pak(self.server / 'pak64')
        self.make_pak(self.server / 'pak128')
        self.configure_pak('pak128/')
        item = self.item()
        item['pak'] = str(self.source)
        self.env['execute_scheduled_update'](item)
        self.assertEqual(self.env['start_code'], 6)
        self.assertEqual(self.body.read_bytes(), b'old executable')
        self.assertEqual((self.server / 'pak128' / 'ground.Outside.pak').read_bytes(), b'old pak')
        self.assertEqual((self.server / 'pak64' / 'ground.Outside.pak').read_bytes(), b'old pak')

    def test_configured_external_path_is_ignored(self):
        target = self.root / 'external-pak'
        self.make_pak(target)
        self.configure_pak(str(target))
        with self.assertRaisesRegex(ValueError, 'update_pak_target_ambiguous'):
            self.env['get_update_pak_target']()

    def test_missing_or_ambiguous_target_does_not_change_executable(self):
        for count in range(3):
            if count:
                self.make_pak(self.server / ('pak' + str(count)))
            if count == 1:
                continue
            with self.assertRaisesRegex(ValueError, 'update_pak_target_ambiguous'):
                self.env['replace_update_files'](str(self.new_body), str(self.source))
            self.assertEqual(self.body.read_bytes(), b'old executable')

    def test_configuration_is_ignored_when_one_pakset_exists(self):
        target = self.server / 'pak64'
        self.make_pak(target)
        self.configure_pak('missing/')
        self.assertEqual(Path(self.env['get_update_pak_target']()), target)

    def test_marker_name_is_case_sensitive(self):
        for index, name in enumerate(['ground.outside.pak', 'Ground.Outside.pak', 'ground.Outside.PAK']):
            with self.subTest(name=name):
                folder = self.server / ('wrong-case-' + str(index))
                folder.mkdir()
                (folder / name).write_bytes(b'wrong case')
                with self.assertRaisesRegex(ValueError, 'update_pak_target_ambiguous'):
                    self.env['get_update_pak_target']()
        target = self.server / 'correct'
        self.make_pak(target)
        self.assertEqual(Path(self.env['get_update_pak_target']()), target)

    def test_search_is_exactly_one_level_deep_and_requires_a_file(self):
        (self.server / 'ground.Outside.pak').write_bytes(b'root marker')
        self.make_pak(self.server / 'nested' / 'pak64')
        (self.server / 'not-a-pak' / 'ground.Outside.pak').mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, 'update_pak_target_ambiguous'):
            self.env['get_update_pak_target']()

    def test_overlapping_sources_are_rejected_before_copying(self):
        target = self.server / 'pak64'
        self.make_pak(target)
        for source in [target, target / 'update', self.server]:
            if source != target:
                (source / 'ground.Outside.pak').parent.mkdir(parents=True, exist_ok=True)
                (source / 'ground.Outside.pak').write_bytes(b'source')
            with self.assertRaisesRegex(ValueError, 'update_pak_paths_overlap'):
                self.env['replace_update_files'](str(self.new_body), str(source))
            self.assertEqual(self.body.read_bytes(), b'old executable')

    def test_waits_for_process_exit_before_replacing(self):
        self.env['get_pid'].side_effect = [123, 123, 123, None]
        def sleep(seconds):
            self.assertEqual(self.body.read_bytes(), b'old executable')
        self.clock.sleep.side_effect = sleep
        self.env['execute_scheduled_update'](self.item())
        self.assertEqual(self.body.read_bytes(), b'new executable')
        self.assertEqual(self.clock.sleep.call_count, 3)
        self.env['get_pid'].assert_called_with('simutrans.exe', use_cache=False)
        self.assertEqual(self.env['start_code'], 2)

    def test_waits_beyond_sixty_seconds_without_timeout(self):
        self.env['get_pid'].side_effect = [123] * 120 + [None]
        def sleep(seconds):
            self.assertEqual(seconds, 1)
            self.assertEqual(self.body.read_bytes(), b'old executable')
        self.clock.sleep.side_effect = sleep
        self.env['execute_scheduled_update'](self.item())
        self.assertEqual(self.clock.sleep.call_count, 120)
        self.assertEqual(self.body.read_bytes(), b'new executable')
        self.assertEqual(self.env['start_code'], 2)
        self.env['app'].after.assert_not_called()

    def test_copy_failure_requires_manual_recovery(self):
        self.env['replace_update_files'] = Mock(side_effect=PermissionError('locked'))
        self.env['execute_scheduled_update'](self.item())
        self.assertEqual(self.env['start_code'], 6)
        self.env['app'].master.after.assert_not_called()

    def test_success_with_exit_option_updates_before_closing(self):
        item = self.item()
        item['restart_server'] = 0
        self.env['execute_scheduled_update'](item)
        self.assertEqual(self.body.read_bytes(), b'new executable')
        self.assertEqual(self.env['start_code'], 8)
        self.env['app'].master.after.assert_called_once_with(0, self.env['app'].master.destroy)

    def test_scheduled_workflow_keeps_registered_notice_time(self):
        item = self.item()
        item['when'] += datetime.timedelta(seconds=20)
        self.env['execute_scheduled_update'](item, start_at_scheduled_time=True)
        wait = self.env['server_stop'].call_args.kwargs['notice_wait_seconds']
        self.assertGreater(wait, 0)
        self.assertLessEqual(wait, 20)
        self.assertEqual(self.body.read_bytes(), b'new executable')


if __name__ == '__main__':
    unittest.main()
