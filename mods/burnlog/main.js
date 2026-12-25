// Token and cost history as a dialog. burnlog.py does the work; this draws its
// report: first what is already stored, then again after collecting new usage.

import { View, div } from "gpui-kit";
import { v_flex, h_flex, ScrollHandle } from "gpui-base";
import { platform } from "os";
import { appHome, checking, closeOverlay, exec, focused, props, settings, spaces, theme } from "herdr";

const SCOPES = [["This project", "--current"], ["Open projects", "--open"], ["All projects", "--all"]];
const PERIODS = [["Today", "--daily"], ["This month", "--monthly"], ["Last month", "--last-month"], ["All time", "--all-time"]];
const ALL_TIME = 3;
const CHART = 96; // height of the tallest column
const PLUS = 9; // room for a "+" after a cost

// Whether spreadsheets on this computer expect 12,34 rather than 12.34.
async function decimalComma() {
  const [command, args] = platform().startsWith("win")
    ? ["reg", ["query", "HKCU\\Control Panel\\International", "/v", "sDecimal"]]
    : ["locale", ["decimal_point"]];
  return exec(command, args).then((r) => r.stdout.trim().endsWith(","), () => false);
}

export default class BurnLog extends View {
  init(_props, cx) {
    this.period = ALL_TIME;
    this.project = null; // a project opened from a list
    this.session = null; // a session opened from a project
    this.section = 0;
    this.row = -1; // the list row picked with the arrows
    this.reports = {}; // what was already shown, by arguments
    this.report = null;
    this.error = null;
    this.status = "Collecting new usage…";
    this.copied = null; // which of the two was copied last: "table" or "resume"
    this.size = null;
    this.scroll = ScrollHandle.new();
    this.handle = cx.focus_handle();
    // Taken once: the dialog reports on the pane it was opened from.
    const at = focused();
    this.cwd = at?.cwd ?? null;
    this.machine = spaces().find((s) => s.id === at?.space)?.machine ?? null;
    this.scope = this.cwd ? 0 : 2;
    if (checking()) return;
    this.handle.focus();
    this.load(cx);
    cx.spawn(async (cx) => {
      const failed = await this.burnlog(["collect"], { timeout: 600000 }).then(() => null, (e) => e);
      this.status = failed ? "Not updated" : "Up to date";
      this.reports = {};
      await this.fetch();
      if (failed) this.error = `New usage could not be collected: ${failed.message}`;
      cx.notify();
    });
  }

  // Usage lives where the agents ran, so the script runs there, from its own copy of the mod.
  async burnlog(args, options) {
    const r = this.machine
      ? await exec("sh", ["-c", 'exec python3 "$HOME/.config/herdr-app/mods/burnlog/burnlog.py" "$@"', "sh", ...args], { ...options, on: this.machine })
      : await exec("python3", [`${appHome()}/mods/burnlog/burnlog.py`, ...args], options);
    if (r.stderr.includes("invalid choice")) throw new Error(`BurnLog on ${this.machine ?? "this computer"} is an older version. Copy the mod there again.`);
    if (r.code !== 0) throw new Error(r.stderr.trim() || `burnlog.py exited with ${r.code}`);
    return r.stdout;
  }

  wanted() {
    return [...(this.session ? ["--session", this.session] : this.project ? ["--project", this.project] : [SCOPES[this.scope][1]]), PERIODS[this.period][1]];
  }

  async fetch() {
    const args = this.wanted(), key = args.join(" "), reports = this.reports;
    let report = null, error = null;
    try {
      report = JSON.parse(await this.burnlog(["report", ...args], args[0] === "--current" ? { cwd: this.cwd } : {}));
      reports[key] = report;
    } catch (e) {
      error = e.message;
    }
    if (key !== this.wanted().join(" ")) return; // something else was picked meanwhile
    this.report = report ?? this.report;
    this.error = error;
    this.loading = false;
  }

  load(cx) {
    const known = this.reports[this.wanted().join(" ")];
    this.error = null;
    this.row = -1;
    this.loading = !known;
    if (known) this.report = known;
    else cx.spawn(async (cx) => {
      await this.fetch();
      cx.notify();
    });
    cx.notify();
  }

  // Any of scope, period, project and session; what isn't given stays, but a session belongs to its project.
  go(to, cx) {
    if (to.scope === 0 && !this.cwd) return;
    if ("scope" in to || "project" in to) this.session = null;
    Object.assign(this, to);
    this.load(cx);
  }

  open(id, cx) {
    this.go(this.report.project ? { session: id } : { project: id }, cx);
  }

  up(cx) {
    this.go(this.session ? { session: null } : { project: null }, cx);
  }

  sections() {
    return [this.report?.session ? "Timeline" : this.report?.project ? "Sessions" : "Projects", "Models", "Skills", "Why"];
  }

  turn(section, cx) {
    this.section = (section + 4) % 4;
    this.row = -1;
    cx.notify();
  }

  move(step, cx) {
    const rows = this.section === 0 && !this.loading ? this.report?.projects ?? this.report?.sessions ?? [] : [];
    let at = this.row < 0 && step < 0 ? rows.length : this.row;
    do at += step; while (rows[at] && !rows[at].id);
    if (!rows[at]) return;
    this.row = at;
    this.scroll.scroll_to_item(at);
    cx.notify();
  }

  copyResume(cx) {
    const resume = this.report?.session?.resume;
    if (resume) this.clip(resume, "resume", cx);
  }

  clip(text, what, cx) {
    cx.write_to_clipboard(text);
    this.copied = what;
    cx.timer.after(3000, (cx) => { this.copied = null; cx.notify(); });
    cx.notify();
  }

  // Tab-separated, so that pasting fills the cells of a spreadsheet.
  copy(cx) {
    cx.spawn(async (cx) => {
      try {
        const comma = await decimalComma();
        this.clip(await this.burnlog(["export", PERIODS[this.period][1], "--tabs", ...(comma ? ["--decimal-comma"] : [])]), "table", cx);
      } catch (e) {
        this.error = `The table could not be copied: ${e.message}`;
      }
      cx.notify();
    });
  }

  key(e, cx) {
    const { key } = e;
    if (key === "escape") return closeOverlay(props().overlay);
    if (key === "backspace" && (this.project || this.session)) return this.up(cx);
    if (key === "up") return this.move(-1, cx);
    if (key === "down") return this.move(1, cx);
    if (key === "enter" && this.row >= 0) return this.open((this.report.projects ?? this.report.sessions)[this.row].id, cx);
    if (key === "left") return this.turn(this.section - 1, cx);
    if (key === "right") return this.turn(this.section + 1, cx);
    if (key === "p") return this.go({ period: (this.period + 1) % PERIODS.length }, cx);
    if (key === "c") return this.copy(cx);
    if (key === "r") return this.copyResume(cx);
    if (key in { 1: 0, 2: 0, 3: 0 }) return this.go({ scope: key - 1, project: null }, cx);
  }

  // One choice out of a few, side by side in a shared frame.
  choice(id, names, picked, pick, off = -1) {
    const t = theme();
    return h_flex().flex_none().p(2).gap(2).rounded(8).bg(t.background).children(names.map((name, i) =>
      div().id(`${id}-${i}`).px(10).py(4).rounded(6).whitespace_nowrap()
        .bg(i === picked ? t.selected : t.background)
        .text_color(i === off ? t.dim : i === picked ? t.foreground : t.muted)
        .when(i === off, (el) => el.tooltip("BurnLog was opened without a focused terminal"))
        .when(i !== off, (el) => el.cursor_pointer().hover((s) => s.text_color(t.foreground)).on_click((_e, cx) => pick(i, cx)))
        .child(name)));
  }

  link(id, label, onClick) {
    const t = theme();
    return div().id(id).flex_none().px(8).py(4).rounded(6).cursor_pointer().whitespace_nowrap().text_color(t.muted)
      .hover((s) => s.bg(t.hover).text_color(t.foreground)).on_click(onClick).child(label);
  }

  back() {
    return this.link("back", "‹ Back", (_e, cx) => this.up(cx)).ml(-8);
  }

  mono(el) {
    return el.font_family(settings().font_family ?? "JetBrains Mono");
  }

  title(r) {
    const count = r.projects?.filter((row) => row.id).length;
    return h_flex().h(22).flex_1().min_w(0).gap(4).items_center()
      .when(Boolean(this.project || this.session), (el) => el.child(this.back()))
      .child(div().id("title").tooltip(r.name ?? "All of these").flex_1().min_w(0).truncate().text_size(14).font_medium().text_color(theme().foreground)
        .child(r.name ?? `${count} ${count === 1 ? "project" : "projects"}`));
  }

  cost(r, size) {
    return div().id("cost").text_size(size).line_height(`${size + 8}px`).font_semibold().text_color(theme().foreground)
      .tooltip("≈ is estimated from list prices, + means that some usage has no known price")
      .child(r.total.cost === "?" ? "No price" : r.total.cost + (r.total.partial ? "+" : ""));
  }

  summary(r) {
    const t = theme(), { total } = r, top = r.top_skills?.[0];
    const line = (value, rest) => h_flex().gap(6).items_baseline().whitespace_nowrap()
      .child(div().min_w(0).truncate().font_medium().text_color(t.foreground).child(value)).child(div().flex_none().text_color(t.muted).child(rest));
    const note = total.cost === "?" ? "No price is known for these models"
      : total.partial ? `At API prices; ${total.unpriced_tokens} tokens have none`
        : "At API prices, not subscription fees";
    return v_flex().w(270).flex_none().gap(3)
      .child(h_flex().child(this.title(r)))
      .child(this.cost(r, 34))
      .child(div().text_size(11).text_color(t.muted).child(note))
      .child(div().h(6))
      .child(line(`${total.hours} hours`, total.agent_hours === total.hours ? "of agent work" : `${total.agent_hours} over all agents`))
      .child(line(`${total.tokens} tokens`, total.cache === "?" ? "" : `${total.cached} of them cached`))
      .when(Boolean(r.session), (el) => el.child(line(r.session.agent, r.session.branch && `on ${r.session.branch}`)))
      .when(Boolean(top) && !r.session, (el) => el.child(line(top.name, `top skill, ${top.uses} ${top.uses === "1" ? "use" : "uses"}`)));
  }

  chart(r) {
    const t = theme();
    const peak = r.columns.findIndex((c) => c.size === 1);
    return v_flex().flex_1().min_w(0).gap(4)
      .child(div().text_size(11).text_color(t.muted).child(`${r.measure} by ${r.by}, ${r.dates}${r.columns.some((c) => c.expired) ? "; red: the cache had expired" : ""}`))
      .child(div().h(14))
      .child(h_flex().h(CHART).items_end().border_b_1().border_color(t.border).children(r.columns.map((c, i) =>
        v_flex().id(`column-${i}`).relative().flex_1().min_w(0).h_full().justify_end().items_center().rounded_t(3)
          .tooltip(c.cost ? `${c.name}: ${c.cost}, ${c.tokens} tokens${c.chat ? `, chat of ${c.chat}` : ""}${c.expired ? `, ${c.expired} for an expired cache` : ""}` : `${c.name}: no usage`)
          .hover((s) => s.bg(t.hover))
          .when(i === peak, (el) => el.child(h_flex().absolute().top(-17).left(-40).right(-40).justify_center()
            .text_size(11).text_color(t.muted).whitespace_nowrap().child(r.measure === "Cost" ? c.cost : c.tokens)))
          .when(c.size > 0, (el) => el.child(div().w("70%").max_w(24).h(Math.max(2, c.size * CHART)).rounded_t(3).bg(c.expired ? t.blocked : t.accent))))))
      .child(h_flex().h(14).children(r.columns.map((c) =>
        h_flex().flex_1().min_w(0).justify_center().whitespace_nowrap().text_size(11).text_color(t.muted).child(c.label))));
  }

  bar(share, most, width) {
    return div().w(width).flex_none().child(div().w(share && Math.max(2, width * share / most)).h(8).rounded_r(3).bg(theme().accent));
  }

  // columns: [title, width (0: the rest), cell, "number" | "cost" | "bar"]; most: the share of a full bar
  table(id, columns, rows, most = rows[0].share, scroll = true) {
    const t = theme();
    const cell = (width, kind) => (width ? div().w(width).flex_none() : div().flex_1().min_w(0)).truncate()
      .when(kind === "number" || kind === "cost", (el) => el.text_right())
      .when(kind === "cost", (el) => el.pr(PLUS));
    const head = h_flex().flex_none().px(8).pb(4).gap(12).text_size(11).text_color(t.muted)
      .children(columns.map(([title, width, , kind]) => cell(width, kind).child(title)));
    const body = rows.map((row, i) =>
      h_flex().id(`${id}-${i}`).h(28).flex_none().px(8).gap(12).items_center().rounded(6).text_color(t.foreground)
        .when(Boolean(row.id), (el) => el.cursor_pointer().bg(i === this.row ? t.selected : t.popover)
          .hover((s) => s.bg(i === this.row ? t.selected : t.hover))
          .on_click((_e, cx) => this.open(row.id, cx)))
        .children(columns.map(([, width, show, kind]) => {
          if (kind === "bar") return this.bar(row.share, most || 1, width);
          const el = cell(width, kind).child(show(row) || " ");
          // The "+" hangs outside the digits, so they stay aligned.
          return kind ? this.mono(el).relative().when(kind === "cost" && row.partial, (el) => el.child(div().absolute().top(0).right(0).child("+"))) : el;
        })));
    return scroll
      ? v_flex().flex_1().min_h(0).child(head)
        .child(v_flex().id(`${id}-rows`).flex_1().min_h(0).mr(-12).pr(12).overflow_y_scrollbar().track_scroll(this.scroll).children(body))
      : v_flex().flex_none().child(head).children(body);
  }

  breakdown(r) {
    const t = theme();
    const cost = ["Cost", 92, (row) => row.cost, "cost"];
    const tokens = ["Tokens", 64, (row) => row.tokens, "number"];
    const hours = ["Hours", 48, (row) => row.hours, "number"];
    const share = ["Share", 44, (row) => `${Math.round(row.share * 100)}%`, "number"];
    const bar = ["", 130, null, "bar"];
    if (this.section === 1) {
      return this.table("models", [
        ["Model", 0, (row) => row.name], ["Agent", 86, (row) => row.agent], bar, cost, tokens,
        ["Input", 60, (row) => row.input, "number"], ["Output", 60, (row) => row.output, "number"], ["Cache", 60, (row) => row.cache, "number"],
      ], r.models);
    }
    if (this.section === 0 && r.session) {
      return this.table("timeline", [
        ["Worked from", 130, (row) => row.name], ["After a pause of", 100, (row) => row.pause, "number"], ["For", 60, (row) => row.worked, "number"],
        ["Calls", 48, (row) => row.calls, "number"], ["Chat size", 80, (row) => row.chat, "number"], ["", 0, () => ""],
        ["Expired cache", 92, (row) => row.expired, "number"], cost, tokens,
      ], r.stretches, 1);
    }
    if (this.section === 0 && r.project) {
      return this.table("sessions", [
        ["Costliest sessions", 0, (row) => row.name], ["Last used", 104, (row) => row.last_used], ["Agent", 76, (row) => row.agent],
        ["Model", 120, (row) => row.model], cost, hours, tokens, ["", 8, () => "›"],
      ], r.sessions);
    }
    if (this.section === 0) {
      return this.table("projects", [
        ["Project", 0, (row) => row.name], bar, share, cost, hours, ["All agents", 72, (row) => row.agent_hours, "number"], tokens,
        ["", 8, (row) => (row.id ? "›" : "")],
      ], r.projects);
    }
    if (this.section === 2) {
      if (!r.skills?.length) return div().px(8).text_color(t.muted).child("No skills were used here.");
      const skills = (id, title, rows, scroll) => this.table(id, [
        [title, 0, (row) => row.name], bar, share, ["Uses", 48, (row) => row.uses, "number"], cost, tokens,
      ], rows, rows[0].share, scroll);
      if (r.skills.length <= 10) return skills("skills", "Skills by cost", r.skills);
      return v_flex().id("skills-view").flex_1().min_h(0).overflow_y_scrollbar().gap(14)
        .child(skills("top-skills", "Top 10 by uses", r.top_skills, false))
        .child(skills("skills", "All skills by cost", r.skills, false));
    }
    if (!r.why) return div().px(8).text_color(t.muted).child("Nothing here has a known cost.");
    const parts = (id, title, rows) => this.table(id, [
      [title, 0, (row) => row.name], ["", 240, null, "bar"], share, cost,
    ], rows.map(([name, cost, share]) => ({ name, cost, share })), 1, false);
    return v_flex().id("why").flex_1().min_h(0).overflow_y_scrollbar().gap(14)
      .child(parts("parts", "Spent on", r.why.parts))
      .when(r.why.causes.length > 0, (el) => el.child(parts("causes", "Of that, and these overlap", r.why.causes)))
      .child(v_flex().px(8).gap(4).text_color(t.muted).children(r.why.notes));
  }

  empty(r) {
    const t = theme();
    const [words, label, to] = this.period !== ALL_TIME
      ? ["in this period", "Show all time", { period: ALL_TIME }]
      : ["yet", "Show all projects", { scope: 2, project: null }];
    return v_flex().flex_1().items_center().justify_center().gap(8)
      .child(div().text_color(t.muted).child(`${r.name ? `${r.name} has no` : "No"} usage ${words}.`))
      .when(this.period !== ALL_TIME || this.scope !== 2, (el) => el.child(this.link("instead", label, (_e, cx) => this.go(to, cx))))
      .when(Boolean(this.project || this.session), (el) => el.child(this.back()));
  }

  content(r) {
    const t = theme();
    if (!r) return [div().flex_1().text_color(t.muted).child(this.error ? "" : "Reading the stored history…")];
    if (!r.total) return [this.empty(r)];
    const short = this.size && this.size.height < 460; // no room for the chart above a list
    return [
      short ? h_flex().flex_none().items_center().gap(12).px(8).child(this.title(r)).child(this.cost(r, 16))
        : h_flex().flex_none().items_start().gap(24).px(8).child(this.summary(r)).child(this.chart(r)),
      h_flex().flex_none().gap(18).px(8).border_b_1().border_color(t.border).children(this.sections().map((name, i) =>
        div().id(`section-${i}`).py(6).cursor_pointer().border_b(2)
          .border_color(i === this.section ? t.accent : t.popover)
          .text_color(i === this.section ? t.foreground : t.muted)
          .hover((s) => s.text_color(t.foreground))
          .on_click((_e, cx) => this.turn(i, cx)).child(name))),
      this.breakdown(r),
    ];
  }

  hints() {
    const t = theme();
    const opens = this.section === 0 && !this.report?.session;
    const keys = [["← →", "views"], ...(opens ? [["↑ ↓ Enter", "open"]] : []), ...(this.project || this.session ? [["Backspace", "back"]] : []),
      ["P", "period"], ["1 2 3", "projects"], ["Esc", "close"]];
    return keys.map(([key, does]) => h_flex().gap(5).flex_none().whitespace_nowrap()
      .child(div().text_color(t.muted).child(key)).child(div().text_color(t.dim).child(does)));
  }

  render() {
    const t = theme();
    return v_flex()
      .id("burnlog")
      .track_focus(this.handle)
      .on_key_down((e, cx) => this.key(e, cx))
      .on_size_change((size, cx) => { this.size = size; cx.notify(); })
      .size_full()
      .min_h(0)
      .p(16)
      .gap(14)
      .bg(t.popover)
      .text_size(12.5)
      .child(h_flex().flex_none().items_center().gap(8)
        .child(this.choice("scope", SCOPES.map(([name]) => name), this.scope,
          (scope, cx) => this.go({ scope, project: null }, cx), this.cwd ? -1 : 0))
        .child(div().flex_1())
        .child(this.choice("period", PERIODS.map(([name]) => name), this.period, (period, cx) => this.go({ period }, cx))))
      .when(Boolean(this.error), (el) => el.child(div().flex_none().px(8).text_color(t.blocked).child(this.error)))
      .child(v_flex().flex_1().min_h(0).gap(12).opacity(this.loading && this.report ? 0.5 : 1).children(this.content(this.report)))
      .child(h_flex().flex_none().items_center().gap(14).px(8).text_size(11).children(this.hints())
        .child(div().flex_1())
        .child(div().whitespace_nowrap().text_color(t.dim).child(this.machine ? `${this.machine}: ${this.status}` : this.status))
        .when(Boolean(this.report?.session?.resume), (el) => el.child(this.link("resume",
          this.copied === "resume" ? "Copied, paste it into a terminal" : "Copy resume command (R)", (_e, cx) => this.copyResume(cx))))
        .child(this.link("copy", this.copied === "table" ? "Copied, paste it into a spreadsheet" : "Copy monthly table (C)", (_e, cx) => this.copy(cx))));
  }
}
