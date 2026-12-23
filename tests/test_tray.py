"""Tray lifecycle with fake shells only. No desktop, native DLLs or window required."""
import ctypes as c
import struct
import unittest
from unittest.mock import Mock, patch

from ui import tray


class TrayLifecycle(unittest.TestCase):
    def setUp(self):
        self.root, self.icon = Mock(), Mock()
        self.icon.clicked = False
        self.icon.ready.return_value = True
        create = patch.object(tray, "_create", return_value=self.icon)
        self.create = create.start()
        self.addCleanup(create.stop)
        self.tray = tray.Tray(self.root)
        self.addCleanup(self.tray.close)

    def test_explicit_disabled_mode_never_uses_host(self):
        self.assertFalse(tray.Tray(self.root, enabled=False).minimize())
        self.root.iconify.assert_called_once()
        self.create.assert_not_called()
        self.root.withdraw.assert_not_called()

    def test_unavailable_host(self):
        self.create.return_value = None
        self.assertFalse(self.tray.minimize())
        self.root.iconify.assert_called_once()
        self.root.withdraw.assert_not_called()

    def test_failure_after_partial_setup(self):
        self.icon.open.side_effect = OSError()
        self.assertFalse(self.tray.minimize())
        self.icon.close.assert_called_once()
        self.root.iconify.assert_called_once()
        self.root.withdraw.assert_not_called()

    def test_activation_restores_and_cleans_up(self):
        self.assertTrue(self.tray.minimize())
        self.assertTrue(self.tray.minimize())
        self.create.assert_called_once()
        self.root.withdraw.assert_called_once()
        self.icon.clicked = True
        self.root.after.call_args.args[1]()
        self.root.deiconify.assert_called_once()
        self.root.lift.assert_called_once()
        self.icon.close.assert_called_once()

    def test_hidden_window_recovers_from_shell_loss_or_error(self):
        self.assertTrue(self.tray.minimize())
        self.icon.ready.side_effect = RuntimeError()
        self.root.after.call_args.args[1]()
        self.root.deiconify.assert_called_once()
        self.icon.close.assert_called_once()

    def test_temporary_restore_failure_keeps_icon_until_restored(self):
        self.tray.minimize()
        self.icon.clicked = True
        self.root.deiconify.side_effect = [OSError(), None]
        self.root.after.call_args.args[1]()
        self.icon.close.assert_not_called()
        self.root.after.call_args.args[1]()
        self.assertEqual(self.root.deiconify.call_count, 2)
        self.icon.close.assert_called_once()

    def test_failed_monitoring_timer_restores_immediately(self):
        self.root.after.side_effect = RuntimeError()
        self.assertFalse(self.tray.minimize())
        self.root.deiconify.assert_called_once()
        self.icon.close.assert_called_once()

    def test_wait_for_host_confirmation(self):
        self.icon.ready.side_effect = [None, True, False]
        self.assertTrue(self.tray.minimize())
        self.root.withdraw.assert_not_called()
        self.root.after.call_args.args[1]()
        self.root.withdraw.assert_called_once()
        self.root.after.call_args.args[1]()
        self.root.deiconify.assert_called_once()

    def test_docking_timeout_never_hides(self):
        self.icon.ready.return_value = None
        with patch.object(tray.time, "monotonic", side_effect=[0, .1, 2]):
            self.assertTrue(self.tray.minimize())
            self.root.after.call_args.args[1]()
        self.root.withdraw.assert_not_called()
        self.icon.close.assert_called_once()
        self.root.iconify.assert_called_once()

    def test_close_cancels_pending_callbacks(self):
        self.tray.minimize()
        self.tray.close()
        self.tray.close()
        self.assertFalse(self.tray.minimize())
        self.root.after_cancel.assert_called_once()
        self.icon.close.assert_called_once()
        self.root.after.call_args.args[1]()
        self.root.deiconify.assert_not_called()


class FakeProtocols(unittest.TestCase):
    def test_native_wayland_and_remote_x11_keep_normal_minimization(self):
        for system, screen in [("wayland", ":0"), ("x11", "remote:1.0"), ("x11", "")]:
            with (self.subTest(system=system, screen=screen), patch.object(tray.sys, "platform", "linux"),
                  patch.object(tray, "_Xcb") as xcb):
                root = Mock()
                root.tk.call.return_value = system
                root.winfo_screen.return_value = screen
                self.assertFalse(tray.Tray(root).minimize())
                root.iconify.assert_called_once()
                root.withdraw.assert_not_called()
                xcb.assert_not_called()

    def test_no_xembed_selection_never_creates_a_tray_window(self):
        with patch.object(tray.sys, "platform", "linux"), patch.object(tray, "_Xcb") as xcb:
            root = Mock()
            root.tk.call.return_value = "x11"
            root.winfo_screen.return_value = ":1.0"
            x = xcb.return_value
            x.conn, x.screen, x.host.return_value = 1, 0, 0
            self.assertFalse(tray.Tray(root).minimize())
            xcb.assert_called_once_with(":1.0")
            x.disconnect.assert_called_once_with(1)
            root.iconify.assert_called_once()
            root.withdraw.assert_not_called()

    def test_windows_only_confirms_a_real_icon_rectangle(self):
        shell = object.__new__(tray._Windows)
        shell.next_check = 0
        shell.identity = tray._NotifyId()
        shell.location = Mock(return_value=1)
        self.assertIsNone(shell.ready())
        shell.location.return_value = 0
        self.assertIsNone(shell.ready())

        def place(identity, rect):
            point = c.cast(rect, c.POINTER(tray.w.RECT)).contents
            point.right = point.bottom = 16
            return 0

        shell.location.side_effect = place
        self.assertTrue(shell.ready())

    def test_windows_activates_on_click_or_keyboard_only(self):
        shell = object.__new__(tray._Windows)
        shell.forward = Mock(return_value=4)
        shell.clicked = False
        self.assertEqual(shell._receive(0, 0x300, 0, 0, 0, 0), 4)
        self.assertFalse(shell.clicked)
        for event in (0x0202, 0x0400, 0x0401):
            shell.clicked = False
            shell._receive(0, shell.MESSAGE, 0, (1 << 16) | event, 0, 0)
            self.assertTrue(shell.clicked)

    def test_windows_refused_version_releases_icon_and_window(self):
        shell = object.__new__(tray._Windows)
        shell.title = "SweetSpot"
        shell.added = shell.bound = False
        shell.callback = Mock()
        shell.notify = Mock(side_effect=[True, False, True])
        shell.attach = Mock(return_value=1)
        shell.create = Mock(return_value=100)
        shell.load = Mock(return_value=11)
        shell.destroy, shell.free, shell.detach = Mock(), Mock(), Mock()
        with self.assertRaises(OSError):
            shell.open()
        shell.close()
        self.assertEqual([x.args[0] for x in shell.notify.call_args_list], [0, 4, 2])
        shell.free.assert_called_once_with(11)
        shell.destroy.assert_called_once_with(100)

    def test_linux_xembed_request_and_host_loss(self):
        x = object.__new__(tray._Xcb)
        x.conn, x.atom, x.change, x.send = 1, Mock(side_effect=[7, 8]), Mock(), Mock()
        x.flush = Mock(return_value=1)
        x.dock(14, 88)
        self.assertEqual(struct.unpack("=BBH7I", x.send.call_args.args[-1]), (33, 32, 0, 88, 8, 0, 0, 14, 0, 0))
        icon = tray._XEmbed(Mock(), "test", ":0.0")
        icon.x, icon.window, icon.next_check = Mock(), Mock(), 0
        icon.window.winfo_width.return_value = icon.window.winfo_height.return_value = 24
        icon.window.winfo_screenwidth.return_value = icon.window.winfo_screenheight.return_value = 100
        icon.window.winfo_rootx.return_value = 30000
        icon.window.winfo_rooty.return_value = 0
        icon.x.host.return_value = icon.host = 88
        icon.handle = 14
        icon.x.parent.return_value = icon.original_parent = 100
        self.assertIsNone(icon.ready())
        icon.x.parent.return_value = 22
        self.assertIsNone(icon.ready())
        icon.window.winfo_rootx.return_value = 50
        self.assertTrue(icon.ready())
        icon.next_check = 0
        icon.x.host.return_value = 0
        self.assertFalse(icon.ready())

    def test_xcb_read_releases_reply_buffer(self):
        x = object.__new__(tray._Xcb)
        x.conn, x.free = 1, Mock()
        reply = (c.c_uint32 * 4)(0, 0, 12, 14)
        self.assertEqual(x._reply(Mock(return_value=reply), 11), 12)
        x.free.assert_called_once_with(reply)
