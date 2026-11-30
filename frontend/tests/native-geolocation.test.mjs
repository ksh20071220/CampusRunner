import test from "node:test";
import assert from "node:assert/strict";
import { NativeBackgroundGeolocation } from "../src/native/background-geolocation.js";
import { RunTracker } from "../run-tracker.js";

function fakePlugin() {
  const plugin = {
    added: [], removed: [], callbacks: new Map(), next: 1, resolveAdd: true,
    addWatcher(options, callback) {
      const id = `w${plugin.next++}`;
      plugin.added.push({ id, options });
      plugin.callbacks.set(id, callback);
      return Promise.resolve(id);
    },
    removeWatcher({ id }) { plugin.removed.push(id); plugin.callbacks.delete(id); return Promise.resolve(); },
    emit(location, error) { for (const callback of plugin.callbacks.values()) callback(location, error); },
  };
  return plugin;
}
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

test("native watcher asks for a background notification and feeds RunTracker", async () => {
  const plugin = fakePlugin();
  const geolocation = new NativeBackgroundGeolocation({ plugin });
  const tracker = new RunTracker({ geolocation, storage: null });
  const started = tracker.start();
  await tick();
  assert.equal(plugin.added.length, 1);
  assert.ok(plugin.added[0].options.backgroundMessage, "foreground-service notification text is required");
  plugin.emit({ latitude: 37.5, longitude: 127, accuracy: 5, time: 1_700_000_000_000 });
  await started;
  plugin.emit({ latitude: 37.5009, longitude: 127, accuracy: 5, time: 1_700_000_010_000 });
  assert.equal(tracker.getPoints().length, 2);
  assert.equal(tracker.refreshWatch(), false, "background watcher is not restarted on visibility changes");
  const result = tracker.stop();
  assert.equal(result.canSubmit, true);
  await tick();
  assert.deepEqual(plugin.removed, ["w1"]);
});

test("clearWatch before the native id arrives still removes the watcher", async () => {
  const plugin = fakePlugin();
  const geolocation = new NativeBackgroundGeolocation({ plugin });
  const id = geolocation.watchPosition(() => assert.fail("cancelled watcher must not deliver"));
  geolocation.clearWatch(id);
  await tick();
  assert.deepEqual(plugin.removed, ["w1"]);
});

test("permission errors map to the browser PERMISSION_DENIED code", async () => {
  const plugin = fakePlugin();
  const geolocation = new NativeBackgroundGeolocation({ plugin });
  const errors = [];
  geolocation.watchPosition(() => {}, (error) => errors.push(error.code));
  await tick();
  plugin.emit(undefined, Object.assign(new Error("denied"), { code: "NOT_AUTHORIZED" }));
  plugin.emit(undefined, new Error("other"));
  assert.deepEqual(errors, [1, 2]);
});
