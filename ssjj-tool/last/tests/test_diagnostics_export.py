import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "toolbox"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import diagnostics
from risk import proxy


class DiagnosticExportTest(unittest.TestCase):
    def test_session_append_redaction_and_residual_state(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            game = root / "game"
            battle = game / "battle" / "5_64"
            battle.mkdir(parents=True)
            (battle / ".ver.dat").write_bytes(b"proxy bytes")
            log = root / "risk_inject.log"
            log.write_text("older session\n", encoding="utf-8")
            baseline = diagnostics._stat(log)
            with log.open("a", encoding="utf-8") as f:
                f.write('event password="hunter2" username=alice '
                        'url=http://example.test/login.php?token=secret&server=5\n')
                f.write("Cookie: sid=veryprivate; other=something\n")
                f.write("traceback line one\n  continued line\n")
            session = root / "session.log"
            session.write_text("startup\n", encoding="utf-8")
            output = root / "report.txt"
            with patch.object(diagnostics, "_START", time.time() - 10), \
                 patch.object(diagnostics, "_LOG", session), \
                 patch.object(diagnostics, "_BASELINE", {str(log.resolve()): baseline}), \
                 patch.object(diagnostics, "_sources", return_value={str(log.resolve()): log}), \
                 patch.object(diagnostics, "_game_dir", return_value=game), \
                 patch.object(diagnostics, "_ROOT", root), \
                 patch.object(diagnostics, "_windows_events", return_value="Faulting module: example.dll"), \
                 patch.object(diagnostics, "_wer_reports", return_value="report signature"), \
                 patch.object(diagnostics, "_windows_integrity", return_value="VBS status=2"), \
                 patch.object(diagnostics, "_windows_security_evidence", return_value="Threat Name=Example threat\nPath=file: C:/ssjj-toolbox/hid.dll\nusername=private_user"), \
                 patch.object(diagnostics, "_probe_av_and_mitigations", return_value=["[本机杀软与安全事件]", "  AV: mock"]):
                self.assertEqual(diagnostics.export(output), str(output.resolve()))
            text = output.read_text(encoding="utf-8")
            self.assertIn("Faulting module: example.dll", text)
            self.assertIn("report signature", text)
            self.assertIn("=== DLL 加载策略与安全环境探针 ===", text)
            self.assertIn("Threat Name=Example threat", text)
            self.assertIn("Path=file: C:/ssjj-toolbox/hid.dll", text)
            self.assertNotIn("private_user", text)
            self.assertIn("traceback line one\n  continued line", text)
            self.assertIn(".ver.dat", text)
            self.assertNotIn("older session", text)
            for secret in ("hunter2", "alice", "secret", "veryprivate", "other=something"):
                self.assertNotIn(secret, text)

    def test_wer_signatures_include_matching_app_without_private_report_data(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / "Microsoft" / "Windows" / "WER" / "ReportArchive"
            matching = archive / "AppCrash_SSJJ_BattleClient_Unity"
            matching.mkdir(parents=True)
            (matching / "Report.wer").write_text(
                "EventType=APPCRASH\nSig[0].Value=SSJJ_BattleClient_Unity.exe\n"
                "Sig[3].Value=ntdll.dll\nSig[6].Value=c0000005\n"
                "AppPath=C:\\private\\secret.exe\n", encoding="utf-16")
            (matching / "sample.dmp").write_bytes(b"private dump")
            unrelated = archive / "AppCrash_other"
            unrelated.mkdir()
            (unrelated / "Report.wer").write_text(
                "Sig[0].Value=other.exe\nSig[3].Value=other.dll\n", encoding="utf-8")
            result = diagnostics._wer_reports(time.time() - 10, root)
            self.assertIn("Sig[6].Value=c0000005", result)
            self.assertIn("转储=sample.dmp 大小=12", result)
            self.assertNotIn("private dump", result)
            self.assertNotIn("private\\secret", result)
            self.assertNotIn("other.dll", result)

    def test_retained_windows_handle_captures_child_exit_code(self):
        if diagnostics.os.name != "nt":
            self.skipTest("Windows process handles")
        import subprocess
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.3); raise SystemExit(37)"])
        handle = diagnostics._WindowsProcessHandle(process.pid)
        try:
            process.wait(timeout=5)
            self.assertIn("0x00000025", handle.exit_status())
        finally:
            handle.close()

    def test_security_evidence_requests_recent_named_defender_events(self):
        if diagnostics.os.name != "nt":
            self.skipTest("Windows security event collection")
        from types import SimpleNamespace
        result = SimpleNamespace(returncode=0, stdout="Threat Name=Trojan:Win32/Example\nPath=file: C:/ssjj-toolbox/hid.dll\nAction Name=Quarantine", stderr="")
        with patch.object(diagnostics.subprocess, "run", return_value=result) as run:
            output = diagnostics._windows_security_evidence(1700000000)
        self.assertIn("Threat Name=Trojan:Win32/Example", output)
        self.assertIn("Action Name=Quarantine", output)
        args, kwargs = run.call_args
        self.assertIn("1116,1117,1118", args[0][-1])
        self.assertIn("$e.ToXml()", args[0][-1])
        self.assertEqual(kwargs["env"]["SSJJ_DIAG_FROM"], str(1700000000 - 86400))
        self.assertEqual(kwargs["timeout"], 20)

    def test_security_event_xml_extracts_only_relevant_fields(self):
        if diagnostics.os.name != "nt":
            self.skipTest("Windows PowerShell event parsing")
        real_run = diagnostics.subprocess.run
        prefix = r'''
function Get-WinEvent {
  param($FilterHashtable,$MaxEvents,$ErrorAction)
  if ($FilterHashtable.LogName -ne 'Microsoft-Windows-Windows Defender/Operational') { return }
  $e=[pscustomobject]@{ TimeCreated=[datetime]::Now; Id=1116; ProviderName='Defender'; RecordId=12; LevelDisplayName='Warning'; ProcessId=44; Message='ssjj-toolbox detection' }
  $e | Add-Member ScriptMethod ToXml { return '<Event><EventData><Data Name="Threat Name">Trojan:Win32/Example!ml</Data><Data Name="Path">file: C:\Users\demo\AppData\Local\ssjj-toolbox\hid.dll</Data><Data Name="Action Name">Quarantine</Data><Data Name="Detection User">private_user</Data></EventData></Event>' }
  return $e
}
'''
        def run_with_fixture(args, **kwargs):
            args = list(args)
            args[-1] = prefix + args[-1]
            return real_run(args, **kwargs)
        with patch.object(diagnostics.subprocess, "run", side_effect=run_with_fixture):
            result = diagnostics._windows_security_evidence(1700000000)
        self.assertIn("Threat Name=Trojan:Win32/Example!ml", result)
        self.assertIn("Action Name=Quarantine", result)
        self.assertIn("ssjj-toolbox", result)
        self.assertNotIn("private_user", result)

    def test_proxy_observer_handles_partial_utf8_and_log_truncation(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "proxy.log"
            old = b"old session\n"
            path.write_bytes(old)
            offset = len(old)
            text = "[proxy] 载荷已加载\n".encode("utf-8")
            cut = text.index("载".encode("utf-8")) + 1
            with path.open("ab") as stream:
                stream.write(text[:cut])
            offset, pending, lines = diagnostics._read_proxy_updates(path, offset, b"")
            self.assertEqual(lines, [])
            with path.open("ab") as stream:
                stream.write(text[cut:])
            offset, pending, lines = diagnostics._read_proxy_updates(path, offset, pending)
            self.assertEqual(lines, ["[proxy] 载荷已加载"])
            path.write_bytes(b"new\n")
            offset, pending, lines = diagnostics._read_proxy_updates(path, offset, pending)
            self.assertEqual(lines, ["new"])

    def test_exit_status_reports_known_and_unknown_without_guessing(self):
        class Process:
            def __init__(self, value): self.value = value
            def wait(self, timeout):
                self.timeout = timeout
                return self.value
        self.assertIn("0xC0000005", diagnostics._process_exit_status(Process(0xC0000005)))
        self.assertEqual(diagnostics._process_exit_status(Process(None)), "退出码=不可用")
        class Failure:
            def wait(self, timeout): raise PermissionError()
        self.assertIn("不可用(PermissionError)", diagnostics._process_exit_status(Failure()))

    def test_redact_myeasylog2_escaped_json_and_preserves_config_keys(self):
        line_escaped = (
            r'launch args: "wd.ssjj.4399://lobby?{\"isRpg2\":\"0\",\"serverId\":\"3\",'
            r'\"username\":\"3212608853\",\"sign\":\"0f30adb92b00b71e292606341afc4837\",'
            r'\"fcmClientIp\":\"198.51.100.10\",\"fcmSign\":\"ec5c570c9f8ca17747a4560127eedffa\",'
            r'\"signConfigFileName\":\"sign_ca3909761ae4bd9d39e8a234cc42fa63.xml\",'
            r'\"globalSignConfigFileName\":\"sign_cd48d5b936f4358ec18eb7b3edf7e544.xml\",'
            r'\"testClientSignConfigFileName\":\"\",'
            r'\"cdnIp\":\"120.221.107.158\",'
            r'\"extParams\":\"%7B%5C%22isMicroClient%5C%22%3A1%2C%5C%22clientIp%5C%22%3A%5C%22203.0.113.42%5C%22%2C%5C%22deviceInfo%5C%22%3A%5C%22AA%3ABB%3ACC%3ADD%3AEE%3AFF%5C%22%7D\"}&isUnityLobby=1"'
        )
        line_plain = (
            'Launcher la: {"isRpg2":"0","serverId":"3","username":"3212608853",'
            '"sign":"0f30adb92b00b71e292606341afc4837","fcmClientIp":"198.51.100.10",'
            '"clientIp":"203.0.113.43","cdnIp":"120.221.107.158",'
            '"fcmSign":"ec5c570c9f8ca17747a4560127eedffa",'
            '"signConfigFileName":"sign_ca3909761ae4bd9d39e8a234cc42fa63.xml",'
            '"extParams":"%7B%5C%22clientIp%5C%22%3A%5C%22203.0.113.44%5C%22%2C%5C%22deviceInfo%5C%22%3A%5C%22AA%3ABB%3ACC%3ADD%3AEE%3AFF%5C%22%7D"}'
        )
        out = diagnostics.redact(line_escaped + "\n" + line_plain)
        for secret in (
            "3212608853",
            "0f30adb92b00b71e292606341afc4837",
            "ec5c570c9f8ca17747a4560127eedffa",
            "198.51.100.10",
            "203.0.113.42",
            "203.0.113.43",
            "203.0.113.44",
            "AA%3ABB%3ACC%3ADD%3AEE%3AFF",
        ):
            self.assertNotIn(secret, out)
        self.assertIn(r'\"username\":\"[REDACTED]\"', out)
        self.assertIn(r'\"sign\":\"[REDACTED]\"', out)
        self.assertIn(r'\"fcmSign\":\"[REDACTED]\"', out)
        self.assertIn(r'\"fcmClientIp\":\"[REDACTED]\"', out)
        self.assertIn('"clientIp":"[REDACTED]"', out)
        self.assertIn('%5C%22clientIp%5C%22%3A%5C%22[REDACTED]%5C%22', out)
        self.assertIn('"cdnIp":"120.221.107.158"', out)
        self.assertIn('"username":"[REDACTED]"', out)
        self.assertIn('"sign":"[REDACTED]"', out)
        self.assertIn('signConfigFileName', out)
        self.assertIn('globalSignConfigFileName', out)
        self.assertIn('testClientSignConfigFileName', out)
        self.assertIn('sign_ca3909761ae4bd9d39e8a234cc42fa63.xml', out)
        self.assertIn(r'\"serverId\":\"3\"', out)

    def test_redact_uname_battle_sign_and_custom_protocol_urls(self):
        sample = "\n".join([
            "[1125/210752:ERROR:GameGuardManager.cpp(362)] NP send user name error: id:7,uname:3212608853,type:1,gcid:0",
            "21:08:48,205 INFO GameBootConfig: ServerId: 3, Sign: e3c993e8754765201741739a312c268a, SignFileName: , Timestamp: 1795612115122",
            "Connect Tcp, RoomId 123 UserId 456 Sign 0123456789abcdef0123456789abcdef LoginType Unity",
            "assign=keepme design=keep2 resign=keep3",
            "proto1=wd.ssjj.4399://lobby?username=alice&sign=secret_sig&serverId=3",
            "proto2=wd.ssjj.4399://lobby?%7B%22username%22%3A%22bob_encoded%22%2C%22sign%22%3A%22deadbeef01234567%22%2C%22signConfigFileName%22%3A%22keep.xml%22%7D",
            "encoded=foo%3Fusername%3Dcharlie_enc%26sign%3Dcafe0123456789ab%26server%3D3",
        ])
        out = diagnostics.redact(sample)
        for secret in (
            "3212608853",
            "e3c993e8754765201741739a312c268a",
            "0123456789abcdef0123456789abcdef",
            "alice",
            "secret_sig",
            "bob_encoded",
            "deadbeef01234567",
            "charlie_enc",
            "cafe0123456789ab",
        ):
            self.assertNotIn(secret, out)
        self.assertIn("uname:[REDACTED],type:1", out)
        self.assertIn("Sign: [REDACTED], SignFileName: ,", out)
        self.assertIn("Sign [REDACTED] LoginType Unity", out)
        self.assertIn("assign=keepme design=keep2 resign=keep3", out)
        self.assertIn("signConfigFileName%22%3A%22keep.xml", out)

    def test_redact_empty_values_do_not_corrupt_following_fields(self):
        sample = (
            r'\"username\":\"\",\"testClientSignConfigFileName\":\"\",\"serverId\":\"3\"'
            '\n'
            'url=https://ptlogin.4399.com/login?username=&next=ok'
        )
        out = diagnostics.redact(sample)
        self.assertIn(r'\"username\":\"\",\"testClientSignConfigFileName\":\"\",\"serverId\":\"3\"', out)
        self.assertIn("next=%5BREDACTED%5D", out)

    def test_redact_cli_la_and_json_org_base64_payloads(self):
        b64 = "ChtodHRwOi8vY2RuLjQzOTlzc2pqLmNvbS9AzOS8SFXFkMTk5LnNzamouYWJkMDA3LmNvbRiNDiCjDyj25afyq9BM"
        sample = "\n".join([
            f"Run From Command SSJJ_BattleClient_Unity.exe -npopen 1 --la {b64} --ua wd",
            f"Launcher la: -window-mode borderless --la {b64} --ua wd",
            "22:12:33,613 INFO  GameController - GameBootConfig: --la",
            f"22:12:33,613 INFO  GameController - GameBootConfig: {b64}",
            "22:12:33,613 INFO  GameController - GameBootConfig: --ua",
            f"22:12:33,616 INFO  GameController - json org:{b64}",
            "22:12:33,613 INFO  GameController - GameBootConfig: -configmd5 4e7e6b4b42b0d83472d8dae65a13a13c",
        ])
        out = diagnostics.redact(sample)
        self.assertNotIn(b64, out)
        self.assertIn("-npopen 1 --la [REDACTED] --ua wd", out)
        self.assertIn("-window-mode borderless --la [REDACTED] --ua wd", out)
        self.assertIn("GameBootConfig: --la\n22:12:33,613 INFO  GameController - GameBootConfig: [REDACTED]", out)
        self.assertIn("GameController - json org:[REDACTED]", out)
        self.assertIn("-configmd5 4e7e6b4b42b0d83472d8dae65a13a13c", out)

    def test_file_state_lists_battle_dirs_all_ver_dats_baks_and_proxy_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            game = root / "game"
            src = root / "src_version.dll"
            src.write_bytes(b"built-proxy-bytes")
            src_sha = hashlib.sha256(src.read_bytes()).hexdigest()
            src_md5 = hashlib.md5(src.read_bytes()).hexdigest()

            b3 = game / "battle" / "3_64"
            b3.mkdir(parents=True)
            (b3 / "SSJJ_BattleClient_Unity.exe").write_bytes(b"unity-exe")
            (b3 / "hid.dll").write_bytes(src.read_bytes())
            (b3 / ".hid.dat").write_bytes(src.read_bytes())
            (b3 / "hid.dll.bak-20261127-100000").write_bytes(b"hid-bak")
            (b3 / "version.dll").write_bytes(src.read_bytes())
            (b3 / ".ver.dat").write_bytes(src.read_bytes())
            (b3 / ".ver1.dat").write_bytes(b"older-alt")
            (b3 / ".ver10.dat").write_bytes(b"alt-10")
            (b3 / "version.dll.bak-20261125-130049").write_bytes(b"bak-bytes")

            state = {"ts": 1700000000.0, "md5": src_md5, "installed": {str(b3): {"md5": src_md5, "ts": 1700000000.0}}}
            (root / "proxy_state.json").write_text(json.dumps(state), encoding="utf-8")

            with patch.object(diagnostics, "_game_dir", return_value=game), \
                 patch.object(diagnostics, "_ROOT", root), \
                 patch.object(proxy, "dll_source", return_value=str(src)):
                report = diagnostics._file_state()

            self.assertIn("proxy_source=", report)
            self.assertIn(src_sha, report)
            self.assertIn(src_md5, report)
            self.assertIn("DUAL_CONFLICT", report)
            self.assertIn("LEGACY_VERSION_RESIDUAL", report)
            self.assertIn("BAK_RESIDUAL", report)
            self.assertIn("MULTI_ALT", report)
            self.assertIn("hid.dll", report)
            self.assertIn(".hid.dat", report)
            self.assertIn("hid.dll.bak-20261127-100000", report)
            self.assertIn(".ver.dat", report)
            self.assertIn(".ver1.dat", report)
            self.assertIn(".ver10.dat", report)
            self.assertIn("version.dll.bak-20261125-130049", report)
            self.assertIn("proxy_state updated=", report)
            self.assertIn("proxy_state.entry dir=", report)

    def test_dll_load_policy_probe_lists_registry_and_battle_binary_attrs(self):
        with tempfile.TemporaryDirectory() as folder:
            game = Path(folder) / "game"
            b3 = game / "battle" / "3_64"
            b3.mkdir(parents=True)
            exe_bytes = b"unity-exe-payload"
            player_bytes = b"unity-player-payload"
            hid_bytes = b"proxy-hid-dll"
            dll_bytes = b"proxy-version-dll"
            (b3 / "SSJJ_BattleClient_Unity.exe").write_bytes(exe_bytes)
            (b3 / "UnityPlayer.dll").write_bytes(player_bytes)
            (b3 / "hid.dll").write_bytes(hid_bytes)
            (b3 / "version.dll").write_bytes(dll_bytes)

            with patch.object(diagnostics, "_game_dir", return_value=game), \
                 patch.object(diagnostics, "_probe_av_and_mitigations", return_value=["[本机杀软与安全事件]", "  AV: Windows Defender"]):
                probe = diagnostics._dll_load_policy_probe()

            self.assertIn("KnownDLLs:", probe)
            self.assertIn("has_hid=", probe)
            self.assertIn("SessionManager:", probe)
            self.assertIn("IFEO(SSJJ_BattleClient_Unity.exe):", probe)
            self.assertIn("AppCompatFlags\\Layers(HKLM):", probe)
            self.assertIn("AppCompatFlags\\Layers(HKCU):", probe)
            self.assertIn(hashlib.sha256(exe_bytes).hexdigest()[:16], probe)
            self.assertIn(hashlib.sha256(player_bytes).hexdigest()[:16], probe)
            self.assertIn(hashlib.sha256(hid_bytes).hexdigest()[:16], probe)
            self.assertIn(hashlib.sha256(dll_bytes).hexdigest()[:16], probe)
            self.assertIn("motw=none", probe)

    def test_recreated_log_reads_from_start(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "debug.log"
            log.write_text("old text much longer than new\n", encoding="utf-8")
            baseline = diagnostics._stat(log)
            log.write_text("new crash\n", encoding="utf-8")
            self.assertIn("new crash", diagnostics._read_session_part(log, baseline))

    def test_remove_renamed_proxy_keeps_unknown_file(self):
        with tempfile.TemporaryDirectory() as folder:
            battle = Path(folder)
            dll_name = getattr(proxy, "NAME", "hid.dll")
            alt_name = getattr(proxy, "RENAMED", ".hid.dat")
            own = battle / alt_name
            own.write_bytes(b"our proxy")
            unknown = battle / dll_name
            unknown.write_bytes(b"unknown original")
            known_hash = hashlib.md5(own.read_bytes()).hexdigest()
            state = {"md5": known_hash, "installed": {str(battle): {"md5": known_hash}}}
            with patch.object(proxy, "battle_dirs", return_value=[str(battle)]), \
                 patch.object(proxy, "_load_state", return_value=state), \
                 patch.object(proxy, "_save_state"), \
                 patch.object(proxy, "our_md5", return_value=known_hash):
                ok, msg = proxy.uninstall()
            self.assertTrue(ok, msg)
            self.assertFalse(own.exists())
            self.assertEqual(unknown.read_bytes(), b"unknown original")


if __name__ == "__main__":
    unittest.main()
