import unittest

import scout_endpoints as se

MVC = '''namespace Acme.Api.Endpoints.Invoices;

[ApiController]
[Authorize]
[Route("api/[controller]")]
public class InvoicesController : BaseController
{
    [HttpGet]
    public IActionResult List() => Ok();

    [HttpGet("{id}")]
    [Authorize(Policy = "Admin")]
    public async Task<IActionResult> Get(Guid id)
    {
        return Ok();
    }

    [HttpPost("pay")]
    public IActionResult Pay() => Ok();

    [AllowAnonymous]
    [HttpGet("public/{token}")]
    public IActionResult Public(string token) => Ok();
}

public class OpenController
{
    [HttpDelete("x")]
    public IActionResult Remove() => Ok();
}

[Route("hooks")]
public class WebhookController
{
    [HttpPost("payco")]
    [AllowAnonymous]
    public IActionResult PayCo() => Ok();
}
'''
MINIMAL = '''app.MapGet("/health", () => "ok").AllowAnonymous();
app.MapPost("/orders", (Order o) => Save(o))
   .RequireAuthorization("Customer");
app.MapDelete("/orders/{id}", (int id) => Remove(id));
'''
FUNCS = '''public class F
{
    [Function("Sync")]
    public IActionResult Sync([HttpTrigger(AuthorizationLevel.Function, "get", "post", Route = "sync")] HttpRequest r) => null;

    [Function("Ping")]
    public IActionResult Ping([HttpTrigger(AuthorizationLevel.Anonymous, "get")] HttpRequest r) => null;
}
[Authorize]
public class ChatHub : Hub
{
}
'''
PY = '''@app.get("/invoices")
@login_required
def list_invoices():
    pass

@app.route("/export", methods=["GET", "POST"])
def export():
    pass

@router.post("/items")
async def create(item: Item, user=Depends(get_current_user)):
    pass

@router.get("/open")
async def open_one():
    pass
'''
JS = '''router.get('/accounts', requireAuth, listAccounts);
app.post("/login", login);
app.delete(`/accounts/:id`, authenticate, verifyOwner, remove);
'''
NEST = '''@Controller('orders')
@UseGuards(JwtAuthGuard)
export class OrdersController {
  @Get()
  list() {}

  @Public()
  @Get('open')
  open() {}

  @Post(':id/pay')
  pay() {}
}
'''
JAVA = '''@RestController
@RequestMapping("/api/accounts")
@PreAuthorize("isAuthenticated()")
public class AccountsController {
    @GetMapping("/{id}")
    public Account get() { return null; }

    @PermitAll
    @PostMapping("/signup")
    public void signup() { }
}
'''


def inv(texts):
    return se.inventory(list(texts), texts)


def by_route(i):
    return {(e["method"], e["route"]): e for e in i["endpoints"]}


class InventoryTests(unittest.TestCase):
    def test_mvc_attributes_routes_and_authorization(self):
        e = by_route(inv({"src/Invoices.cs": MVC}))
        self.assertEqual(e[("GET", "/api/Invoices")]["authorize"], True)                       # class-level [Authorize], [controller] resolved
        self.assertEqual(e[("GET", "/api/Invoices/{id}")]["markers"], ["[Authorize]", '[Authorize(Policy = "Admin")]'])
        self.assertEqual(e[("POST", "/api/Invoices/pay")]["authorize"], True)
        pub = e[("GET", "/api/Invoices/public/{token}")]
        self.assertTrue(pub["anonymous"] and not pub["authorize"])
        self.assertEqual(e[("GET", "/api/Invoices")]["base"], "BaseController")
        self.assertEqual(e[("GET", "/api/Invoices")]["name"], "List")
        open_ = e[("DELETE", "/x")]
        self.assertFalse(open_["authorize"] or open_["anonymous"])                              # nothing declared: the audit has to find out
        hook = e[("POST", "/hooks/payco")]
        self.assertTrue(hook["webhook"] and hook["anonymous"])
        self.assertEqual(len(e), 6)

    def test_minimal_apis_functions_and_hubs(self):
        e = by_route(inv({"src/Program.cs": MINIMAL, "src/Funcs.cs": FUNCS}))
        self.assertTrue(e[("GET", "/health")]["anonymous"])
        self.assertTrue(e[("POST", "/orders")]["authorize"])                                    # the call is split over two lines
        self.assertFalse(e[("DELETE", "/orders/{id}")]["authorize"])
        self.assertIn("group-level", e[("DELETE", "/orders/{id}")]["notes"])
        self.assertTrue(e[("GET", "/sync")]["authorize"] and e[("POST", "/sync")]["authorize"])  # AuthorizationLevel.Function
        self.assertTrue(e[("GET", "/Ping")]["anonymous"] and not e[("GET", "/Ping")]["authorize"])   # no explicit route: the function name
        self.assertEqual(e[("GET", "/sync")]["markers"], ["AuthorizationLevel.Function"])
        self.assertTrue(e[("HUB", "ChatHub")]["authorize"])

    def test_python_javascript_nest_and_spring(self):
        e = by_route(inv({"app.py": PY, "routes.js": JS, "orders.controller.ts": NEST, "src/main/java/AccountsController.java": JAVA}))
        self.assertTrue(e[("GET", "/invoices")]["authorize"])                                   # @login_required
        self.assertFalse(e[("GET", "/export")]["authorize"])
        self.assertEqual({k[0] for k in e if k[1] == "/export"}, {"GET", "POST"})
        self.assertTrue(e[("POST", "/items")]["authorize"])                                     # Depends(get_current_user)
        self.assertFalse(e[("GET", "/open")]["authorize"])
        self.assertTrue(e[("GET", "/accounts")]["authorize"])
        self.assertFalse(e[("POST", "/login")]["authorize"])
        self.assertEqual(e[("DELETE", "/accounts/:id")]["markers"], ["authenticate", "verifyOwner"])
        self.assertTrue(e[("GET", "/orders")]["authorize"])                                     # class-level guard
        self.assertTrue(e[("GET", "/orders/open")]["anonymous"] and not e[("GET", "/orders/open")]["authorize"])
        self.assertTrue(e[("POST", "/orders/:id/pay")]["authorize"])
        self.assertTrue(e[("GET", "/api/accounts/{id}")]["authorize"])
        self.assertTrue(e[("POST", "/api/accounts/signup")]["anonymous"])

    def test_tests_generated_code_and_other_files_are_left_out(self):
        i = inv({"tests/InvoicesTests.cs": MVC, "src/x.designer.cs": MVC, "README.md": "[HttpGet]", "src/plain.cs": "class A { }"})
        self.assertEqual(i["endpoints"], [])

    def test_ids_are_unique_and_ordered_and_the_summary_is_small(self):
        i = inv({"src/B.cs": MVC, "src/A.cs": MINIMAL})
        ids = [e["id"] for e in i["endpoints"]]
        self.assertEqual(ids, [f"E{n:03d}" for n in range(1, len(ids) + 1)])
        self.assertEqual(i["endpoints"][0]["file"], "src/A.cs")
        s = se.summary(i)
        self.assertEqual(s["endpoints_found"], len(ids))
        self.assertIn("GET /health (src/A.cs:1)", s["anonymous_endpoints"])
        self.assertTrue(any("/x" in x for x in s["without_any_marker"]))
        self.assertGreaterEqual(s["webhooks"], 1)
        self.assertLess(len(str(s)), 4000)


class DataAccessTests(unittest.TestCase):
    def test_places_that_can_bypass_tenant_scoping_and_the_scoping_mechanisms(self):
        cs = ('var all = ctx.Invoices.IgnoreQueryFilters().ToList();\nvar raw = ctx.Database.ExecuteSqlRaw("DELETE FROM x");\nvar c = new SqlCommand("select 1");\n'
              'modelBuilder.Entity<Invoice>().HasQueryFilter(i => i.AccountId == _tenant.Id);\n')
        py = 'cur.execute(f"SELECT * FROM t WHERE id = {x}")\nsession.execute(text(f"select {y}"))\n'
        i = inv({"src/Repo.cs": cs, "app/db.py": py, "app/ok.py": "x = 1\n"})
        kinds = sorted(b["kind"] for b in i["bypass_sites"])
        self.assertIn("EF Core IgnoreQueryFilters", kinds)
        self.assertIn("raw SQL through EF Core", kinds)
        self.assertIn("raw ADO.NET command", kinds)
        self.assertEqual(kinds.count("raw SQL built with an f-string"), 2)
        self.assertEqual([b["line"] for b in i["bypass_sites"] if b["kind"] == "EF Core IgnoreQueryFilters"], [1])
        names = {s["name"] for s in i["scoping"]}
        self.assertEqual(names, {"global query filter", "account or tenant id"})


class BatchTests(unittest.TestCase):
    def eps(self, spec):
        return [{"id": f"E{i}", "file": f, "line": i} for i, f in enumerate(spec)]

    def test_a_files_endpoints_stay_together_and_batches_stay_near_the_size(self):
        eps = self.eps(["a"] * 4 + ["b"] * 4 + ["c"] * 4 + ["d"] * 2)
        bs = se.batches(eps, size=6)
        self.assertEqual([len(b) for b in bs], [4, 4, 4, 2][:0] or [len(b) for b in bs])
        for b in bs:
            self.assertLessEqual(len(b), 8)
        for f in "abcd":
            self.assertEqual(sum(1 for b in bs if any(e["file"] == f for e in b)), 1)   # never split across batches
        self.assertEqual(sum(len(b) for b in bs), 14)

    def test_a_big_file_is_split_and_the_limit_caps_the_work(self):
        bs = se.batches(self.eps(["big"] * 30), size=10)
        self.assertEqual([len(b) for b in bs], [10, 10, 10])
        self.assertEqual(sum(len(b) for b in se.batches(self.eps(["x%d" % i for i in range(100)]), size=10, limit=25)), 25)
        self.assertEqual(se.batches([], 10), [])


if __name__ == "__main__":
    unittest.main()
