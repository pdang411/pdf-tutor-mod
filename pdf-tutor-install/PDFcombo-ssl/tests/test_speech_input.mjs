import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const source = await readFile(new URL("../quiz_app/static/speech_input.js", import.meta.url), "utf8");
const { createAnswerRecognition } = await import(`data:text/javascript;base64,${Buffer.from(source).toString("base64")}`);

function setup() {
  const instances = [], transcripts = [], statuses = [], active = [];
  class Recognition {
    constructor() { instances.push(this); }
    start() { this.onstart?.(); }
    stop() { this.stopped = true; }
    abort() { this.aborted = true; }
    result(...segments) {
      this.onresult({ results: segments.map(([text, isFinal]) => Object.assign([{ transcript: text }], { isFinal })) });
    }
    end() { this.onend(); }
    error(error) { this.onerror({ error }); }
  }
  globalThis.window = { SpeechRecognition: Recognition };
  Object.defineProperty(globalThis, "navigator", { value: { language: "en-US" }, configurable: true });
  const controller = createAnswerRecognition({
    onTranscript: value => transcripts.push(value),
    onStatus: value => statuses.push(value),
    onActive: value => active.push(value),
  });
  return { instances, transcripts, statuses, active, controller };
}

test("final and interim segments survive restart and graceful stop", t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { controller, instances, transcripts, active } = setup();
  controller.start();
  const first = instances[0];
  assert.equal(first.continuous, true);
  assert.equal(first.interimResults, true);
  first.result(["one", true], ["two", false], ["three", false]);
  assert.equal(transcripts.at(-1), "one two three");
  first.result(["one", true], ["two", true]);
  first.end();
  t.mock.timers.tick(350);
  const second = instances[1];
  assert.ok(second);
  second.result(["three", true], ["four", false]);
  assert.equal(transcripts.at(-1), "one two three four");
  controller.stop();
  assert.equal(second.stopped, true);
  second.result(["three", true], ["four", true]);
  second.end();
  assert.equal(transcripts.at(-1), "one two three four");
  assert.deepEqual(active, [true, false]);
});

test("cancel clears transcript and ignores late recognition events", () => {
  const { controller, instances, transcripts, active } = setup();
  controller.start();
  const first = instances[0];
  first.result(["partial", false]);
  controller.cancel();
  first.result(["late", true]);
  first.end();
  assert.equal(first.aborted, true);
  assert.equal(transcripts.at(-1), "");
  assert.deepEqual(active, [true, false]);
});

test("stop during reconnect retains finalized speech without restarting", t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { controller, instances, transcripts } = setup();
  controller.start();
  instances[0].result(["saved", true], ["unfinished", false]);
  instances[0].end();
  controller.stop();
  t.mock.timers.tick(400);
  assert.equal(instances.length, 1);
  assert.equal(transcripts.at(-1), "saved");
});

test("fatal errors retain captured speech and report the error", () => {
  const { controller, instances, transcripts, statuses, active } = setup();
  controller.start();
  instances[0].result(["saved", true], ["unfinished", false]);
  instances[0].error("not-allowed");
  instances[0].end();
  assert.equal(transcripts.at(-1), "saved");
  assert.match(statuses.at(-1), /not-allowed/);
  assert.deepEqual(active, [true, false]);
});

test("capture continues beyond five minutes until the learner stops", t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { controller, instances, transcripts, active } = setup();
  controller.start();
  instances[0].result(["first sentence", true]);
  t.mock.timers.tick(6 * 60 * 1000);
  assert.equal(instances[0].stopped, undefined);
  assert.deepEqual(active, [true]);
  instances[0].result(["first sentence", true], ["second sentence", true]);
  controller.stop();
  instances[0].end();
  assert.equal(transcripts.at(-1), "first sentence second sentence");
  assert.deepEqual(active, [true, false]);
});

test("silence does not end capture", () => {
  const { controller, instances, transcripts, statuses, active } = setup();
  controller.start();
  instances[0].result(["before pause", true]);
  instances[0].error("no-speech");
  assert.deepEqual(active, [true]);
  assert.match(statuses.at(-1), /No speech/);
  instances[0].result(["before pause", true], ["after pause", true]);
  controller.stop();
  instances[0].end();
  assert.equal(transcripts.at(-1), "before pause after pause");
});
