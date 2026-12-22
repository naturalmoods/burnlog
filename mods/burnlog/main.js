// Token and cost history as a dialog. burnlog.py does the work; this shows its
// tables: first what is already stored, then again after collecting new usage.

import { View, div } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { appHome, checking, closeOverlay, exec, focused, props, settings, spaces, theme } from "herdr";

const VIEWS = [
  ["Current project", ["current"]],
  ["Open projects", ["projects", "--open-projects"]],
  ["All projects", ["projects", "--all-projects"]],
  ["Models", ["models", "--open-projects"]],
  ["History", ["history"]],
];

const PERIODS = [["All time", "--all-time"], ["This month", "--monthly"], ["Today", "--daily"]];

export default class BurnLog extends View {
  init(_props, cx) {
    this.view = 0;
    this.period = 0;
    this.lines = [];
    this.error = null;
    this.status = "Collecting…";
    this.handle = cx.focus_handle();
    // Taken once: the dialog reports on the pane it was opened from.
    const at = focused();
    this.cwd = at?.cwd ?? null;
    this.machine = spaces().find((s) => s.id === at?.space)?.machine ?? null;
    if (checking()) return;
    this.handle.focus();
    this.load(cx);
    cx.spawn(async (cx) => {
      const failed = await this.burnlog(["collect"], { timeout: 600000 }).then(() => null, (e) => e);
      this.status = failed ? "Not updated" : "Up to date";
      await this.report();
      if (failed) this.error = `Collecting failed: ${failed.message}`;
      cx.notify();
    });
  }

  // Usage lives where the agents ran, so the script runs there, from its own copy of the mod.
  async burnlog(args, options) {
    const r = this.machine
      ? await exec("sh", ["-c", 'exec python3 "$HOME/.config/herdr-app/mods/burnlog/burnlog.py" "$@"', "sh", ...args], { ...options, on: this.machine })
      : await exec("python3", [`${appHome()}/mods/burnlog/burnlog.py`, ...args], options);
    if (r.code !== 0) throw new Error(r.stderr.trim() || `burnlog.py exited with ${r.code}`);
    return r.stdout;
  }

  async report() {
    const { view, period } = this, current = view === 0;
    let lines = [], error = null;
    if (current && !this.cwd) {
      error = "No terminal is focused.";
    } else {
      try {
        lines = (await this.burnlog([...VIEWS[view][1], PERIODS[period][1]], current ? { cwd: this.cwd } : {})).trimEnd().split("\n");
      } catch (e) {
        error = e.message;
      }
    }
    if (view !== this.view || period !== this.period) return; // another tab was picked meanwhile
    this.lines = lines;
    this.error = error;
  }

  load(cx) {
    cx.spawn(async (cx) => {
      await this.report();
      cx.notify();
    });
  }

  show(view, period, cx) {
    this.view = (view + VIEWS.length) % VIEWS.length;
    this.period = period % PERIODS.length;
    this.lines = [];
    this.error = null;
    this.load(cx);
    cx.notify();
  }

  tabs(id, names, picked, pick) {
    const t = theme();
    return names.map(([name], i) =>
      div().id(`${id}-${i}`).px(10).py(4).rounded(6).cursor_pointer()
        .bg(i === picked ? t.selected : t.popover)
        .text_color(i === picked ? t.foreground : t.muted)
        .hover((s) => s.text_color(t.foreground))
        .on_click((_e, cx) => pick(i, cx))
        .child(name));
  }

  render() {
    const t = theme();
    return v_flex()
      .id("burnlog")
      .track_focus(this.handle)
      .on_key_down((e, cx) => {
        if (e.key === "escape") return closeOverlay(props().overlay);
        if (e.key === "left") return this.show(this.view - 1, this.period, cx);
        if (e.key === "right") return this.show(this.view + 1, this.period, cx);
        if (e.key === "p") return this.show(this.view, this.period + 1, cx);
      })
      .size_full()
      .min_h(0)
      .p(18)
      .gap(12)
      .bg(t.popover)
      .text_size(12)
      .child(
        h_flex().gap(4).items_center()
          .children(this.tabs("view", VIEWS, this.view, (i, cx) => this.show(i, this.period, cx)))
          .child(div().flex_1())
          .child(div().text_color(t.dim).child(this.machine ? `${this.machine} · ${this.status}` : this.status)),
      )
      .child(h_flex().gap(4).items_center()
        .children(this.tabs("period", PERIODS, this.period, (i, cx) => this.show(this.view, i, cx))))
      .when(Boolean(this.error), (el) => el.child(div().text_color(t.blocked).child(this.error)))
      .child(
        v_flex().id("report").flex_1().min_h(0).overflow_y_scrollbar()
          .font_family(settings().font_family ?? "JetBrains Mono")
          .children(this.lines.map((line) => {
            const [text, bar] = line.split(/(?=█)/, 1).concat(line.match(/█+$/) ?? []);
            return h_flex().h(20).flex_none().whitespace_nowrap()
              .text_color(/^(PROJECT|AGENT|MONTH|DAY|HOUR) /.test(line) ? t.accent : t.foreground)
              .child(text || " ")
              .when(Boolean(bar), (el) => el.child(div().w(bar.length * 8).h(12).rounded(2).bg(t.accent)));
          })),
      );
  }
}
