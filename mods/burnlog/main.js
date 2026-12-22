// Token and cost history as a dialog. burnlog.py does the work; this shows its
// tables: first what is already stored, then again after collecting new usage.

import { View, div } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { platform } from "os";
import { appHome, checking, closeOverlay, exec, focused, props, settings, spaces, theme } from "herdr";

const VIEWS = [
  ["Current project", ["current"]],
  ["Open projects", ["projects", "--open-projects", "--ids"]],
  ["All projects", ["projects", "--all-projects", "--ids"]],
  ["Models", ["models", "--open-projects"]],
  ["History", ["history"]],
  ["Why", ["why"]],
];

const PERIODS = [["All time", "--all-time"], ["This month", "--monthly"], ["Last month", "--last-month"], ["Today", "--daily"]];

// Whether spreadsheets on this computer expect 12,34 rather than 12.34.
async function decimalComma() {
  const [command, args] = platform().startsWith("win")
    ? ["reg", ["query", "HKCU\\Control Panel\\International", "/v", "sDecimal"]]
    : ["locale", ["decimal_point"]];
  return exec(command, args).then((r) => r.stdout.trim().endsWith(","), () => false);
}

export default class BurnLog extends View {
  init(_props, cx) {
    this.view = 0;
    this.period = 0;
    this.project = null; // a project opened from a list
    this.row = -1; // the list row picked with the arrows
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
    const { view, period, project } = this, current = view === 0;
    let lines = [], error = null;
    if (current && !this.cwd) {
      error = "No terminal is focused.";
    } else {
      try {
        const args = project ? ["project", project] : VIEWS[view][1];
        const out = await this.burnlog([...args, PERIODS[period][1]], current ? { cwd: this.cwd } : {});
        // A project in a list has its ID after a tab.
        lines = out.trimEnd().split("\n").map((line) => line.split("\t"));
      } catch (e) {
        error = e.message;
      }
    }
    if (view !== this.view || period !== this.period || project !== this.project) return; // something else was picked meanwhile
    this.lines = lines;
    this.error = error;
  }

  load(cx) {
    cx.spawn(async (cx) => {
      await this.report();
      cx.notify();
    });
  }

  show(view, period, cx, project = null) {
    this.view = (view + VIEWS.length) % VIEWS.length;
    this.period = period % PERIODS.length;
    this.project = project;
    this.row = -1;
    this.lines = [];
    this.error = null;
    this.load(cx);
    cx.notify();
  }

  move(step, cx) {
    const rows = this.lines.flatMap(([, project], i) => (project ? [i] : []));
    if (!rows.length) return;
    const at = rows.indexOf(this.row);
    this.row = rows[at < 0 ? (step > 0 ? 0 : rows.length - 1) : Math.min(Math.max(at + step, 0), rows.length - 1)];
    cx.notify();
  }

  // Tab-separated, so that pasting fills the cells of a spreadsheet.
  copy(cx) {
    cx.spawn(async (cx) => {
      try {
        const comma = await decimalComma();
        cx.write_to_clipboard(await this.burnlog(["export", PERIODS[this.period][1], "--tabs", ...(comma ? ["--decimal-comma"] : [])]));
        this.status = "Copied: paste it into a spreadsheet";
      } catch (e) {
        this.error = `Copying failed: ${e.message}`;
      }
      cx.notify();
    });
  }

  button(id, label, onClick) {
    const t = theme();
    return div().id(id).px(10).py(4).rounded(6).cursor_pointer().text_color(t.muted)
      .hover((s) => s.text_color(t.foreground)).on_click(onClick).child(label);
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
        if (e.key === "backspace" && this.project) return this.show(this.view, this.period, cx);
        if (e.key === "up") return this.move(-1, cx);
        if (e.key === "down") return this.move(1, cx);
        if (e.key === "enter" && this.row >= 0) return this.show(this.view, this.period, cx, this.lines[this.row][1]);
        if (e.key === "c") return this.copy(cx);
        if (e.key === "left") return this.show(this.view - 1, this.period, cx);
        if (e.key === "right") return this.show(this.view + 1, this.period, cx);
        if (e.key === "p") return this.show(this.view, this.period + 1, cx, this.project);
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
        .when(Boolean(this.project), (el) => el.child(this.button("back", "← Back", (_e, cx) => this.show(this.view, this.period, cx))))
        .children(this.tabs("period", PERIODS, this.period, (i, cx) => this.show(this.view, i, cx, this.project)))
        .child(div().flex_1())
        .child(this.button("copy", "Copy monthly table", (_e, cx) => this.copy(cx))))
      .when(Boolean(this.error), (el) => el.child(div().text_color(t.blocked).child(this.error)))
      .child(
        v_flex().id("report").flex_1().min_h(0).overflow_y_scrollbar()
          .font_family(settings().font_family ?? "JetBrains Mono")
          .children(this.lines.map(([line, project], i) => {
            const bar = line.match(/█*$/)[0].length;
            return h_flex().id(`row-${i}`).h(20).flex_none().whitespace_nowrap()
              .text_color(/^[A-Z ]+$/.test(line) ? t.accent : t.foreground) // table headings
              .when(Boolean(project), (el) => el.cursor_pointer().rounded(4)
                .bg(i === this.row ? t.selected : t.popover)
                .hover((s) => s.bg(t.selected))
                .on_click((_e, cx) => this.show(this.view, this.period, cx, project)))
              .child(line.slice(0, line.length - bar) || " ")
              .when(bar > 0, (el) => el.child(div().w(bar * 8).h(12).rounded(2).bg(t.accent)));
          })),
      );
  }
}
