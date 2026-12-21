"""Pure OLS policy tests; no server access or file mutation."""
import pathlib
import sys
import types
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lib/cr-web"))
if sys.platform == "win32":
    # Only the exception type is required by the pure policy module.
    project = types.ModuleType("project")
    class Stop(RuntimeError):
        pass
    project.Stop = Stop
    sys.modules["project"] = project
from project import Stop
from service_policy import added_cyberpanel_vhosts

DOMAIN = "pawtraitestudio.com"
PROTECTED = "bot.crinfinity.com"
OLD = """serverName server
listener Default {
  address *:80
  map bot.crinfinity.com bot.crinfinity.com
}
listener SSL {
  address *:443
  map bot.crinfinity.com bot.crinfinity.com
}
listener SSL IPv6 {
  address [::]:443
  map bot.crinfinity.com bot.crinfinity.com
}
virtualHost bot.crinfinity.com {
  vhRoot /home/$VH_NAME
  configFile $SERVER_ROOT/conf/vhosts/$VH_NAME/vhost.conf
  allowSymbolLink 1
  enableScript 1
  restrained 1
}
"""
BLOCK = """
virtualHost pawtraitestudio.com {
  vhRoot /home/$VH_NAME
  configFile $SERVER_ROOT/conf/vhosts/$VH_NAME/vhost.conf
  allowSymbolLink 1
  enableScript 1
  restrained 1
}
"""
GOOD = OLD.replace("  map bot.crinfinity.com bot.crinfinity.com\n",
                   "  map bot.crinfinity.com bot.crinfinity.com\n"
                   "  map                     pawtraitestudio.com pawtraitestudio.com\n") + BLOCK

class MainConfigTests(unittest.TestCase):
    def test_exact_and_observed_additions(self):
        self.assertEqual(added_cyberpanel_vhosts(OLD, OLD, PROTECTED), [])
        self.assertEqual(added_cyberpanel_vhosts(OLD, GOOD, PROTECTED), [DOMAIN])

    def test_cyberpanel_appends_terminal_newline(self):
        self.assertEqual(added_cyberpanel_vhosts(OLD.rstrip("\n"), GOOD, PROTECTED), [DOMAIN])
        self.assertEqual(added_cyberpanel_vhosts(OLD.replace("\n", "\r\n"), GOOD, PROTECTED), [DOMAIN])

    def test_preserve_preexisting_system_vhost(self):
        system = "virtualHost Example {\n  vhRoot /example\n  configFile conf/vhosts/Example/vhconf.conf\n}\n"
        self.assertEqual(added_cyberpanel_vhosts(system + OLD, system + GOOD, PROTECTED), [DOMAIN])
        with self.assertRaises(Stop):
            added_cyberpanel_vhosts(system + OLD, system + GOOD + system, PROTECTED)
        with self.assertRaises(Stop):
            added_cyberpanel_vhosts(system + OLD, GOOD, PROTECTED)

    def test_reject_existing_drift_and_unsafe_additions(self):
        malformed = [
            GOOD.replace("address *:80", "address *:81"),
            GOOD.replace("map bot.crinfinity.com bot.crinfinity.com\n", "", 1),
            GOOD.replace("map                     pawtraitestudio.com pawtraitestudio.com", "map pawtraitestudio.com *", 1),
            GOOD.replace("map                     pawtraitestudio.com pawtraitestudio.com", "map pawtraitestudio.com bot.crinfinity.com", 1),
            GOOD.replace("map                     pawtraitestudio.com pawtraitestudio.com", "map pawtraitestudio.com pawtraitestudio.com\n  map pawtraitestudio.com pawtraitestudio.com", 1),
            GOOD.replace("map                     pawtraitestudio.com pawtraitestudio.com", "context / {\n  map pawtraitestudio.com pawtraitestudio.com\n}", 1),
            GOOD + "include /etc/unknown\n",
            GOOD.replace(BLOCK, BLOCK.replace("restrained 1", "restrained 0")),
            GOOD.replace(BLOCK, BLOCK.replace("/home/$VH_NAME", "/home/bot.crinfinity.com")),
            GOOD.replace(BLOCK, BLOCK.replace("vhosts/$VH_NAME/vhost.conf", "vhosts/bot.crinfinity.com/vhost.conf")),
            GOOD + BLOCK,
            OLD + BLOCK,
            GOOD.replace(BLOCK, ""),
            GOOD.replace(BLOCK, BLOCK.replace("enableScript 1", "enableScript 1\n  extra unknown")),
            GOOD.replace("virtualHost pawtraitestudio.com", "virtualHost bot.crinfinity.com"),
        ]
        for i, configured in enumerate(malformed):
            with self.subTest(case=i), self.assertRaises(Stop):
                added_cyberpanel_vhosts(OLD, configured, PROTECTED)

if __name__ == "__main__":
    unittest.main()
