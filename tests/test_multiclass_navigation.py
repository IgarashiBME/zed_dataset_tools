"""Exercise the UI's real save/navigation methods with an in-memory API."""

from pathlib import Path
import shutil
import subprocess
import unittest


class MulticlassNavigationTests(unittest.TestCase):
    def test_filtered_navigation(self):
        runtime = shutil.which("node") or shutil.which("gjs")
        if runtime is None:
            self.skipTest("node or gjs is required for UI navigation tests")
        source = (Path(__file__).resolve().parents[1]
                  / "multiclass_annotator_ui" / "app.js").read_text(encoding="utf-8")
        harness = r'''
const elements = {};
const document = {querySelector(selector) {
  return elements[selector] ||= {
    value: "", textContent: "", dataset: {}, classList: {toggle() {}},
  };
}};
const window = {addEventListener() {}};
const confirm = () => true;
'''
        scenarios = r'''
function check(actual, expected, label) {
  if (actual !== expected) throw new Error(`${label}: ${actual} !== ${expected}`);
}
async function scenario(filter, initialStatus, action, offset, expected, expectedPrevious) {
  const rows = ["A", "B", "C", "D"].map(image_id => ({image_id, status: initialStatus}));
  document.querySelector("#status").value = filter;
  app.offset = offset; app.saving = false; app.dirty = false;
  app.instances = [{id: "test"}]; app.draftHasInput = () => false;
  app.query = function() { return `offset=${this.offset}`; };
  app.loadCurrent = async () => {};
  app.request = async (path, options) => {
    const row = rows.find(row => path.includes(`/api/annotation/${row.image_id}`));
    row.status = options.method === "DELETE" ? "unannotated"
      : options.method === "POST" ? "empty" : "positive";
    return {ok: true};
  };
  globalThis.fetch = async url => {
    const pageOffset = Number(/offset=(\d+)/.exec(url)[1]);
    const filtered = rows.filter(row => !filter || row.status === filter);
    return {ok: true, json: async () => ({
      items: filtered.slice(pageOffset, pageOffset + 2),
      filtered_total: filtered.length, scope_total: rows.length,
      counts: {positive: 0, empty: 0, unannotated: 0}, readiness: [],
    })};
  };
  await app.loadState();
  if (action === "save") await app.save(true);
  else if (action === "empty") await app.saveEmpty();
  else await app.deleteAnnotation();
  check(document.querySelector("#error").textContent, "", "UI error");
  check(app.item?.image_id || null, expected, `${filter}/${action}/${offset}`);
  if (expectedPrevious) {
    // move() starts an asynchronous refresh; await it through this wrapper.
    const originalLoadState = app.loadState;
    let pending;
    app.loadState = function(...args) { return pending = originalLoadState.apply(this, args); };
    try { app.move(-1); await pending; }
    finally { app.loadState = originalLoadState; }
    check(app.item?.image_id, expectedPrevious, "previous image");
  }
}
(async () => {
  await scenario("unannotated", "unannotated", "save", 0, "B");
  await scenario("unannotated", "unannotated", "save", 1, "C", "A");
  await scenario("unannotated", "unannotated", "empty", 0, "B");
  await scenario("", "unannotated", "save", 0, "B", "A");
  await scenario("positive", "positive", "save", 0, "B");
  await scenario("positive", "positive", "delete", 0, "B");
  await scenario("positive", "positive", "empty", 0, "B");
  await scenario("unannotated", "unannotated", "save", 2, "D");
  await scenario("unannotated", "unannotated", "save", 3, "C");
  await scenario("unannotated", "unannotated", "save", 0, "B");
  await app.save(true); check(app.item.image_id, "C", "second save");
  await app.save(true); check(app.item.image_id, "D", "third save");
  await app.save(true); check(app.item, null, "all completed");
})().catch(error => {
  if (typeof process !== "undefined") { console.error(error); process.exit(1); }
  else { printerr(String(error) + "\n" + error.stack); imports.system.exit(1); }
});
'''
        option = "-c" if Path(runtime).name == "gjs" else "-e"
        result = subprocess.run(
            [runtime, option, harness + source + scenarios],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
