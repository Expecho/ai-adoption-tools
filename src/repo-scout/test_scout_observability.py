import unittest

import scout_observability as so

CS = '''using Serilog;
public class Orders
{
    private readonly ILogger<Orders> _logger;

    public void Run(string name)
    {
        _logger.LogInformation($"started {name}");
        Console.WriteLine("debug");
        try { Do(); }
        catch { }
        try { Do(); }
        catch (Exception ex) { return; }
        _logger.LogWarning("password for {User} is {Password}", name, name);
    }

    public void Login(string user)
    {
        // authenticate the user
        _logger.LogInformation("login {User}", user);
    }

    public void Impersonate(string target)
    {
        Switch(target);
    }
}
'''
PY = '''import logging
logger = logging.getLogger(__name__)

def login(user, password, email):
    logger.info(f"login for {user} with password {password}")
    print("email is", email)
    try:
        check(user)
    except Exception:
        pass
    try:
        other()
    except:
        return None
'''
VB = '''Public Class C
    Public Sub Run()
        Try
            Work()
        Catch ex As Exception
        End Try
        On Error Resume Next
    End Sub
End Class
'''


class MeasureTests(unittest.TestCase):
    def measure(self, texts):
        return so.gather(list(texts), texts)

    def test_libraries_unstructured_logging_and_interpolated_messages(self):
        m = self.measure({"src/Orders.cs": CS, "src/login.py": PY, "src/Other.cs": "class A {}"})
        libs = {x["name"]: x["files"] for x in m["logging_libraries"]}
        self.assertEqual(libs["Serilog"], 1)
        self.assertEqual(libs["Microsoft.Extensions.Logging (ILogger)"], 1)
        self.assertEqual(libs["Python logging"], 1)
        self.assertEqual(m["unstructured_logging"]["by_kind"], {"Console.WriteLine or Debug.WriteLine": 1, "print()": 1})
        self.assertEqual(m["interpolated_log_messages"], 2)   # one C# $"..." and one Python f"..."

    def test_swallowed_exceptions_and_generic_handlers(self):
        m = self.measure({"src/Orders.cs": CS, "src/login.py": PY, "src/a.vb": VB})
        s = m["swallowed_exceptions"]
        self.assertEqual(s["by_kind"]["empty catch block"], 1)
        self.assertEqual(s["by_kind"]["catch that only returns or continues"], 1)
        self.assertEqual(s["by_kind"]["except: pass (or return or continue)"], 2)
        self.assertEqual(s["by_kind"]["Catch ... End Try with nothing in it"], 1)
        self.assertEqual(s["by_kind"]["On Error Resume Next"], 1)
        self.assertEqual(s["total"], 6)
        self.assertEqual({x["file"]: x["count"] for x in s["top_files"]}, {"src/login.py": 2, "src/Orders.cs": 2, "src/a.vb": 2})
        self.assertGreaterEqual(m["generic_catch_handlers"], 4)

    def test_sensitive_and_personal_data_in_log_calls_without_reporting_the_text(self):
        m = self.measure({"src/Orders.cs": CS, "src/login.py": PY})
        self.assertEqual(m["sensitive_data_in_log_calls_possible"]["total"], 2)   # the C# warning and the Python info
        self.assertGreaterEqual(m["personal_data_in_log_calls_possible"]["total"], 1)   # print("email is", email)
        text = str(m)
        for word in ("{Password}", "with password {password}"):
            self.assertNotIn(word, text)

    def test_a_function_named_login_is_not_a_log_call(self):
        m = self.measure({"src/a.py": "def login(user, password):\n    return check(user, password)\n\nlogin(u, p)\nlogout(u)\nlogic(password)\n"})
        self.assertEqual(m["sensitive_data_in_log_calls_possible"]["total"], 0)
        real = self.measure({"src/b.py": "logger.warning('bad password %s', password)\nlog.info('token', token)\nprint('secret', secret)\n"})
        self.assertEqual(real["sensitive_data_in_log_calls_possible"]["total"], 3)

    def test_login_and_impersonation_logging(self):
        m = self.measure({"src/Orders.cs": CS, "src/login.py": PY})
        e = m["security_event_logging"]
        self.assertEqual(e["auth_related_files"], 2)
        self.assertEqual(e["of_which_with_a_logging_call"], 2)
        self.assertEqual(e["impersonation_files"], 1)
        # Orders.cs mentions impersonation and logs elsewhere in the file: the measure is per file and approximate
        bare = self.measure({"src/Imp.cs": "class I { void Impersonate(string t) { Switch(t); } }"})
        self.assertEqual(bare["security_event_logging"]["impersonation_files_with_logging_or_audit"], 0)

    def test_correlation_health_and_audit_patterns(self):
        texts = {"src/mw.cs": 'app.MapHealthChecks("/health"); var id = ctx.Request.Headers["X-Correlation-Id"]; Activity.Current?.Id;',
                 "src/model.cs": "public string CreatedBy { get; set; } public bool IsDeleted { get; set; }",
                 "src/audit.cs": "public class AuditLog { }", "db/schema.sql": "ALTER TABLE t SET (SYSTEM_VERSIONING = ON)"}
        m = self.measure(texts)
        self.assertEqual({x["name"] for x in m["correlation_markers"]}, {"X-Correlation-Id / X-Request-Id", "W3C traceparent / Activity"})
        self.assertEqual(m["health_and_metrics_files"], ["src/mw.cs"])
        audit = {x["name"]: x["files"] for x in m["audit_patterns"]}
        self.assertEqual(audit["created / modified by (who changed it)"], 1)
        self.assertEqual(audit["audit log or trail types"], 1)
        self.assertEqual(audit["soft delete"], 1)
        self.assertEqual(audit["history or temporal tables"], 1)

    def test_tests_are_left_out_and_nothing_is_found_in_an_empty_repository(self):
        m = self.measure({"tests/test_a.py": PY, "src/Orders.Tests/OrdersTests.cs": CS})
        self.assertEqual(m["production_files_scanned"], 0)
        self.assertEqual(m["swallowed_exceptions"]["total"], 0)
        self.assertEqual(m["unstructured_logging"]["total"], 0)
        empty = so.gather([], {})
        self.assertEqual(empty["logging_libraries"], [])
        self.assertEqual(empty["infrastructure"]["alert_rules"], 0)

    def test_infrastructure_retention_alerts_workspaces_and_production_log_level(self):
        texts = {"infra/main.bicep": "resource w 'Microsoft.OperationalInsights/workspaces@2022' = { properties: { retentionInDays: 30 } }\n"
                                     "resource a 'Microsoft.Insights/metricAlerts@2018' = {}\nresource d 'Microsoft.Insights/diagnosticSettings@2021' = {}\n"
                                     "resource s 'x' = { properties: { immutabilityPolicy: {} } }\n",
                 "app/appsettings.Production.json": '{"Logging": {"LogLevel": {"Default": "Debug"}}}', "app/appsettings.Development.json": '{"Logging": {"LogLevel": {"Default": "Debug"}}}'}
        i = self.measure(texts)
        self.assertEqual(i["infrastructure"]["retention_values_in_days"], [30])
        self.assertEqual(i["infrastructure"]["alert_rules"], 1)
        self.assertEqual(i["infrastructure"]["log_workspaces"], 1)
        self.assertTrue(i["infrastructure"]["diagnostic_settings"])
        self.assertTrue(i["infrastructure"]["immutability_settings"])
        self.assertEqual(i["debug_or_trace_level_in_production_config"], ["app/appsettings.Production.json"])


if __name__ == "__main__":
    unittest.main()
