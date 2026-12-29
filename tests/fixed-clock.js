// Deterministic Eastern daytime fixtures: tests must not start "today's" games
// tomorrow when CI happens to run in the last three hours of the day.
module.exports = function fixedClock(instant) {
  const now = Date.parse(instant);
  return class FixtureDate extends Date {
    constructor(...args) { super(...(args.length ? args : [now])); }
    static now() { return now; }
  };
};
