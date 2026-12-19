import { Keyboard, X } from "lucide-react";
import { useEffect } from "react";

const GROUPS: { title: string; keys: [string, string][] }[] = [
  {
    title: "Moving through the recording",
    keys: [
      ["← / →  or  PgUp / PgDn", "Previous / next page"],
      ["Shift + ← / →", "Back / forward 1 second"],
      ["Home / End", "Start / end"],
      ["Space", "Play / pause (scroll or auto-page, set in Play)"],
      ["G", "Go to a time"],
      ["N / P", "Next / previous comment (of the chosen category)"],
    ],
  },
  {
    title: "Display",
    keys: [
      ["↑ / ↓", "Sensitivity"],
      ["1 – 9", "Saved views"],
      ["Drag on a channel", "Measure time, frequency and amplitude"],
      ["Esc", "Clear the measurement"],
      ["V", "Show / hide the video (studies with video)"],
      ["F", "Focus view: only the EEG, no header or toolbar"],
      ["A", "Artifact reduction on / off (off again whenever a study is opened)"],
      ["S", "Split view: pin this page beside the EEG, or close the split"],
      ["Shift + S", "Split view: swap the pinned page and the current one"],
      ["[ / ]", "Split view: previous / next page in the pinned pane"],
    ],
  },
  {
    title: "Comments",
    keys: [
      ["C", "Write a comment"],
      ["Click the EEG", "Set the time a new comment goes to"],
      ["E", "Event review: every marked event and open candidate as a small clip"],
      ["U", "Go to the next stretch that has not been on your screen yet"],
    ],
  },
  {
    title: "Writing a report or a daily note",
    keys: [
      [".code then Space or Tab", "Put in the phrase with that code"],
      ["F2", "Go to the next [ ] blank in the text"],
    ],
  },
  {
    title: "Activation and sleep",
    keys: [
      ["M", "Open or close the Activation panel; the keys below work while it is open"],
      ["H", "Hyperventilation: start, or end if it is running"],
      ["O / Shift + O", "Eyes open / eyes closed"],
      ["W  1  2  3  R", "Sleep stage: Awake, N1, N2, N3, REM"],
    ],
  },
  {
    title: "On a touch screen",
    keys: [
      ["Swipe left / right", "Next / previous page"],
      ["Pinch sideways", "Seconds per page"],
      ["Pinch up and down", "Sensitivity"],
      ["Tap", "Set the time a new comment goes to"],
      ["Tap and hold", "Write a comment at that time"],
      ["Measure button, then drag", "Calipers on that channel: time, frequency and amplitude. Drag a corner to adjust; tap to clear"],
    ],
  },
];

/** Every keyboard shortcut of the review screen, including the event-marking keys (?). */
export default function ShortcutsDialog({ categories, canMark, onClose }: { categories: string[]; canMark: boolean; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" || e.key === "?") {
        e.preventDefault();
        e.stopImmediatePropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onClose]);
  const marks = categories.slice(0, 9);
  return (
    <div className="overlay" onClick={onClose}>
      <div className="card modal shortcuts" role="dialog" aria-modal="true" aria-label="Keyboard shortcuts" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <Keyboard size={18} />
          <h3>Keyboard shortcuts</h3>
          <button className="btn ghost icon sm" aria-label="Close" onClick={onClose}><X size={16} /></button>
        </div>
        <div className="shortcuts-grid">
          {GROUPS.map((g) => (
            <section key={g.title}>
              <h4>{g.title}</h4>
              <dl>
                {g.keys.map(([k, v]) => (
                  <div key={k}><dt><kbd>{k}</kbd></dt><dd>{v}</dd></div>
                ))}
              </dl>
            </section>
          ))}
          <section>
            <h4>Mark an event with one key</h4>
            {!canMark ? (
              <p className="faint">You can't add comments to this study.</p>
            ) : marks.length === 0 ? (
              <p className="faint">No comment categories yet. An administrator adds them under Admin → Comment categories.</p>
            ) : (
              <>
                <p className="faint">Adds a comment with that category at the clicked time, or the middle of the page.</p>
                <dl>
                  {marks.map((c, i) => (
                    <div key={c}><dt><kbd>Shift + {i + 1}</kbd></dt><dd>{c}</dd></div>
                  ))}
                </dl>
              </>
            )}
          </section>
        </div>
        <div className="faint" style={{ fontSize: 12 }}>Press <kbd>?</kbd> to open or close this list.</div>
      </div>
    </div>
  );
}
