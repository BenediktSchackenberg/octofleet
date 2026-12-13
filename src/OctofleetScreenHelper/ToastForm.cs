using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Win32;
using OctofleetAgent.Service.Notifications;

namespace OctofleetScreenHelper;

/// <summary>
/// The Octofleet toast: a card in Windows' app theme (light or dark, see CardTheme; it follows a change at once) at
/// the bottom right of the primary screen's work area, like a Windows notification - the purple mascot on the left,
/// "Octofleet", a close X, a heading with a green restart icon, the text and the planned time, and the buttons. Four uses:
/// - restart: Restart now (purple, filled) and Later (outline) with the postpone steps the agent allows, drawn as a
///   menu in the card's style and theme; "Restart later myself" when the policy allows it (the planned time is dropped,
///   the restart happens at the deadline at the latest); always the line "Your PC restarts on ... at the latest";
///   before it "Restart planned for 14:45 (in 1 h 14 min)" (each minute), in the final countdown a ticking
///   "Restart in 14 min 54 s (at 13:44)", no X and no Later (it cannot be dismissed);
/// - info: a notice with the X only (closes itself after 30 s);
/// - consent: Allow / Deny (closing it denies);
/// - sharing: the screen is shared - who views it, since when, Stop sharing (ConfigMgr remote control: session
///   notification indicator); the X only hides the card.
/// It takes no focus from the user's work (shown without activation). Its timer runs only while a countdown or
/// a notice is on screen.
/// </summary>
internal sealed class ToastForm : Form
{
    private enum Kind { Restart, Info, Consent, Sharing }

    // Windows' app theme (light or dark), followed live like Windows' own notifications
    private CardTheme _theme = CardTheme.Current();
    private const int CardWidth = 380;
    private const int Pad = 16;
    private const int TextLeft = 84;

    private readonly ToastText _text;
    private readonly PictureBox _mascot = new() { SizeMode = PictureBoxSizeMode.Zoom, BackColor = Color.Transparent };
    private readonly Label _title = new() { AutoSize = true, BackColor = Color.Transparent };
    private readonly Button _close = new();
    private readonly Panel _icon = new() { BackColor = Color.Transparent };
    // what the card shows: kept here, not read from Control.Visible, which reads false while the form itself is
    // hidden (before the first Show) - the third choice then kept its default bounds at the top left
    private bool _showIcon;
    private bool _showSecondary;
    private bool _showThird;
    private readonly Label _heading = new() { AutoSize = false, BackColor = Color.Transparent };
    private readonly Label _body = new() { AutoSize = false, BackColor = Color.Transparent };
    private readonly Label _when = new() { AutoSize = false, BackColor = Color.Transparent };
    private readonly Label _info = new() { AutoSize = false, BackColor = Color.Transparent };
    private readonly Label _deadline = new() { AutoSize = false, BackColor = Color.Transparent };
    private readonly Button _primary = new();
    private readonly Button _secondary = new();
    private readonly Button _third = new();
    private readonly ContextMenuStrip _steps = new() { ShowImageMargin = false, ShowCheckMargin = false };
    private readonly System.Windows.Forms.Timer _tick = new() { Interval = 1000 };

    private Kind _kind;
    private ToastCommand _command = new();
    // the restart card shows that Windows refused the restart (no buttons, the close button only)
    private bool _failed;
    private DateTime _infoUntil;
    private bool _agentClose;
    private bool _answered;

    /// <summary>The user's answer (postpone, restart_now, dismissed, consent)</summary>
    public event Action<ToastAnswer>? Answered;

    public ToastForm(ToastText text)
    {
        _text = text;
        SuspendLayout();
        // laid out by hand at the monitor's DPI (S): no WinForms auto-scaling on top
        AutoScaleMode = AutoScaleMode.None;
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        TopMost = true;
        StartPosition = FormStartPosition.Manual;
        Font = new Font("Segoe UI", 9.5F);
        Text = text.Title;
        _mascot.Image = LoadMascot();
        _title.Text = text.Title;
        _title.Font = new Font("Segoe UI", 9F);

        _close.Text = "✕";
        _close.Font = new Font("Segoe UI", 9F);
        _close.FlatStyle = FlatStyle.Flat;
        _close.FlatAppearance.BorderSize = 0;
        _close.TabStop = false;
        _close.AccessibleName = text.Close;
        _close.Click += (_, _) => Dismiss();

        _icon.Paint += PaintRestartIcon;
        _heading.Font = new Font("Segoe UI Semibold", 11.5F);
        _when.Font = new Font("Segoe UI Semibold", 9.5F);
        _info.Font = new Font("Segoe UI", 8.5F);
        _deadline.Font = new Font("Segoe UI", 9F);
        foreach (var button in new[] { _primary, _secondary })
        {
            button.FlatStyle = FlatStyle.Flat;
            button.Font = new Font("Segoe UI Semibold", 9.5F);
            button.Cursor = Cursors.Hand;
            button.FlatAppearance.BorderSize = 1;
        }
        _primary.Click += (_, _) => Primary();
        _secondary.Click += (_, _) => Secondary();
        // "Restart later myself": a quiet text button in the button row, or a full-width line above it when it does not fit
        _third.FlatStyle = FlatStyle.Flat;
        _third.FlatAppearance.BorderSize = 0;
        _third.Font = new Font("Segoe UI", 9F, FontStyle.Underline);
        _third.TextAlign = ContentAlignment.MiddleLeft;
        _third.AutoEllipsis = false;
        _third.Cursor = Cursors.Hand;
        _third.Padding = Padding.Empty;
        _third.Click += (_, _) => Third();

        // the Later menu in the card's style: its colors and font, drawn by CardMenuRenderer (not Windows' own menu)
        _steps.Renderer = new CardMenuRenderer(() => _theme);
        _steps.Font = Font;
        _steps.Padding = new Padding(0, 4, 0, 4);
        _steps.HandleCreated += (_, _) => RoundCorners(_steps.Handle);

        _tick.Tick += (_, _) => Tick();

        Controls.AddRange(new Control[] { _mascot, _title, _close, _icon, _heading, _body, _when, _info, _deadline, _primary, _secondary, _third });
        ApplyTheme();
        ResumeLayout(false);
        // the user switches the app mode: the card (and the open Later menu) follow at once, no polling
        SystemEvents.UserPreferenceChanged += OnUserPreferenceChanged;
    }

    private void OnUserPreferenceChanged(object? sender, UserPreferenceChangedEventArgs e)
    {
        // the app mode is a General change (Windows broadcasts "ImmersiveColorSet")
        if (e.Category is not (UserPreferenceCategory.General or UserPreferenceCategory.Color or UserPreferenceCategory.VisualStyle))
            return;
        if (IsDisposed || !IsHandleCreated)
            return;
        BeginInvoke(() =>
        {
            var theme = CardTheme.Current();
            if (theme == _theme)
                return;
            _theme = theme;
            ApplyTheme();
        });
    }

    /// <summary>The theme's colors on the card, its buttons and the Later menu</summary>
    private void ApplyTheme()
    {
        var t = _theme;
        BackColor = t.Back;
        ForeColor = t.Body;
        _title.ForeColor = t.Muted;
        _close.ForeColor = t.Muted;
        _close.BackColor = t.Back;
        _close.FlatAppearance.MouseOverBackColor = t.Hover;
        _close.FlatAppearance.MouseDownBackColor = t.Pressed;
        _heading.ForeColor = t.Strong;
        _body.ForeColor = t.Body;
        _when.ForeColor = t.Strong;
        _info.ForeColor = t.Muted;
        _deadline.ForeColor = t.Body;
        _primary.ForeColor = Color.White;
        _primary.BackColor = CardTheme.Purple;
        _primary.FlatAppearance.BorderColor = CardTheme.Purple;
        _primary.FlatAppearance.MouseOverBackColor = CardTheme.PurpleHover;
        _primary.FlatAppearance.MouseDownBackColor = CardTheme.PurpleHover;
        _secondary.ForeColor = t.Strong;
        _secondary.BackColor = t.Back;
        _secondary.FlatAppearance.BorderColor = t.OutlineBorder;
        _secondary.FlatAppearance.MouseOverBackColor = t.Hover;
        _secondary.FlatAppearance.MouseDownBackColor = t.Pressed;
        _third.BackColor = t.Back;
        _third.ForeColor = t.Link;
        _third.FlatAppearance.MouseOverBackColor = t.Hover;
        _third.FlatAppearance.MouseDownBackColor = t.Pressed;
        _steps.BackColor = t.MenuBack;
        _steps.ForeColor = t.Strong;
        foreach (ToolStripItem item in _steps.Items)
            item.ForeColor = t.Strong;
        _steps.Invalidate();
        Invalidate(true);
    }

    // shown without taking the focus from the user's work, as a tool window (not in Alt+Tab)
    protected override bool ShowWithoutActivation => true;

    protected override CreateParams CreateParams
    {
        get
        {
            var cp = base.CreateParams;
            cp.ExStyle |= 0x00000080;   // WS_EX_TOOLWINDOW
            cp.ExStyle |= 0x00000008;   // WS_EX_TOPMOST
            return cp;
        }
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        RoundCorners(Handle);
    }

    /// <summary>Rounded corners like a Windows 11 notification (no effect on Windows 10)</summary>
    private static void RoundCorners(IntPtr handle)
    {
        try
        {
            var round = 2;   // DWMWCP_ROUND
            DwmSetWindowAttribute(handle, 33, ref round, sizeof(int));
        }
        catch (DllNotFoundException) { }
        catch (EntryPointNotFoundException) { }
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        base.OnPaint(e);
        using var pen = new Pen(_theme.Edge);
        e.Graphics.DrawRectangle(pen, 0, 0, ClientSize.Width - 1, ClientSize.Height - 1);
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        // the final countdown cannot be dismissed (Alt+F4 included); the agent may always close it
        if (!_agentClose && e.CloseReason == CloseReason.UserClosing && _kind == Kind.Restart && _command.Countdown)
        {
            e.Cancel = true;
            return;
        }
        _tick.Stop();
        if (!_agentClose && !_answered)
            Answer(_kind == Kind.Consent ? new ToastAnswer { Type = "consent", Allow = false, RequestId = _command.RequestId }
                                         : new ToastAnswer { Type = "dismissed" });
        base.OnFormClosing(e);
    }

    public void CloseByAgent()
    {
        _agentClose = true;
        if (!IsDisposed) Close();
    }

    /// <summary>A restart card is on screen (a changed plan redraws it)</summary>
    public bool ShowsRestart => _kind == Kind.Restart && Visible;

    public void ShowRestart(ToastCommand command)
    {
        _kind = Kind.Restart;
        _command = command;
        _answered = false;
        _failed = command.Failed;
        if (_failed)
        {
            // Windows refused the restart: say so, nothing to choose - the close button only
            _icon.Visible = _showIcon = true;
            _heading.Text = _text.RestartFailedHeading;
            _body.Text = _text.RestartFailedBody;
            _when.Text = _info.Text = _deadline.Text = "";
            _close.Visible = true;
            _showSecondary = _showThird = false;
            _steps.Items.Clear();
            Present();
            return;
        }
        var job = command.Reason == "job";
        var left = command.LeftToUser && !command.Countdown;
        _icon.Visible = _showIcon = true;
        _heading.Text = left ? _text.LeftToUserHeading : job ? _text.RestartPlannedHeading : _text.UpdatesInstalled;
        if (command.Countdown)
        {
            _body.Text = command.Text ?? _text.CountdownBody;
        }
        else if (left)
        {
            _body.Text = _text.LeftToUserBody;
        }
        else
        {
            _body.Text = command.Text ?? (job ? _text.RestartPlannedBody : _text.RestartRequired);
        }
        var steps = command.Steps ?? Array.Empty<int>();
        _info.Text = command.Countdown || left ? ""
            : command.PostponesUsed > 0 ? _text.PostponesUsed(command.PostponesUsed, command.PostponesMax)
            : steps.Length == 0 && command.PostponesMax > 0 && command.PostponesUsed >= command.PostponesMax ? _text.NoPostponeLeft : "";
        // the deadline, before any postpone too, until the final countdown: nothing the user does moves the restart past it
        _deadline.Text = !command.Countdown && command.Deadline is { } deadline ? _text.AtTheLatest(deadline, command.DeadlineReason) : "";
        _close.Visible = !command.Countdown;
        _primary.Enabled = _secondary.Enabled = _third.Enabled = true;
        _primary.Text = _text.RestartNow;
        _secondary.Text = _text.Later + " ▾";
        _showSecondary = !command.Countdown && steps.Length > 0;
        _third.Text = _text.RestartLaterMyself;
        _showThird = !command.Countdown && command.UserCancel;
        _steps.Items.Clear();
        foreach (var minutes in steps)
        {
            // a step moves the planned restart that much later (RestartPlan.PostponeBase)
            var from = command.RestartAt is { } at && at > DateTimeOffset.Now ? at : DateTimeOffset.Now;
            var until = from.AddMinutes(minutes).ToLocalTime().ToString("t");
            var item = new ToolStripMenuItem($"{_text.Step(minutes)}  ({until})")
            {
                ForeColor = _theme.Strong, Tag = minutes, Font = Font, Padding = new Padding(8, 5, 16, 5),
            };
            item.Click += (_, _) => Answer(new ToastAnswer { Type = "postpone", Minutes = (int)item.Tag! });
            _steps.Items.Add(item);
        }
        // left to the user: no planned time any more, the deadline line says when at the latest
        if (left)
            _when.Text = "";
        else
            UpdateWhen();
        Present();
    }

    public void ShowInfo(ToastCommand command)
    {
        _kind = Kind.Info;
        _command = command;
        _answered = false;
        _icon.Visible = _showIcon = false;
        _heading.Text = command.Heading ?? _text.UpdatesInstalled;
        _body.Text = command.Text ?? _text.UpdatesInstalledBody;
        _when.Text = "";
        _info.Text = "";
        _deadline.Text = "";
        _close.Visible = true;
        _showSecondary = _showThird = false;
        _infoUntil = DateTime.UtcNow.AddSeconds(30);
        Present();
    }

    public void ShowConsent(ToastCommand command)
    {
        _kind = Kind.Consent;
        _command = command;
        _answered = false;
        _icon.Visible = _showIcon = false;
        _heading.Text = command.Heading ?? _text.ScreenShareHeading;
        _body.Text = command.Text ?? _text.ScreenShareConsent;
        _when.Text = "";
        _info.Text = "";
        _deadline.Text = "";
        _close.Visible = true;
        _primary.Text = _text.Allow;
        _secondary.Text = _text.Deny;
        _primary.Enabled = _secondary.Enabled = true;
        _showSecondary = true;
        _showThird = false;
        Present();
    }

    /// <summary>The screen is shared (no consent asked, notice on): who views it, since when, Stop sharing</summary>
    public void ShowSharing(ToastCommand command)
    {
        _kind = Kind.Sharing;
        _command = command;
        _answered = false;
        _icon.Visible = _showIcon = false;
        _heading.Text = _text.ScreenShareHeading;
        _body.Text = command.Text ?? _text.ScreenShareNotice;
        _when.Text = _text.SharedBy(command.Viewer, command.Since ?? DateTimeOffset.Now);
        _info.Text = "";
        _deadline.Text = "";
        _close.Visible = true;
        _primary.Text = _text.StopSharing;
        _primary.Enabled = true;
        _showSecondary = _showThird = false;
        Present();
    }

    /// <summary>Pixels at the monitor's DPI for a length at 96 DPI</summary>
    private int S(int value) => (int)Math.Round(value * DeviceDpi / 96f);

    /// <summary>Lays out the card (the texts' height follows the text), places it, shows it and sets its timer</summary>
    private void Present()
    {
        var width = S(CardWidth);
        var pad = S(Pad);
        var left = S(TextLeft);
        _mascot.Bounds = new Rectangle(pad, pad, S(56), S(56));
        _title.Location = new Point(left, S(12));
        _close.Bounds = new Rectangle(width - S(8) - S(28), S(6), S(28), S(28));
        _icon.Bounds = new Rectangle(left, S(37), S(20), S(20));
        // not _icon.Visible: it reads false while the form itself is hidden (before the first Show), which put
        // the heading under the icon
        var headingLeft = _showIcon ? left + S(26) : left;
        _heading.Bounds = new Rectangle(headingLeft, S(34), width - headingLeft - pad, S(26));
        var textWidth = width - left - pad;
        var y = S(64);
        foreach (var label in new[] { _body, _when, _info, _deadline })
        {
            if (string.IsNullOrEmpty(label.Text))
            {
                label.Visible = false;
                continue;
            }
            var size = TextRenderer.MeasureText(label.Text, label.Font, new Size(textWidth, 0), TextFormatFlags.WordBreak);
            label.Bounds = new Rectangle(left, y, textWidth, size.Height + S(2));
            label.Visible = true;
            y += size.Height + S(6);
        }
        var bottom = Math.Max(y, _mascot.Bottom + S(8));
        // not _primary.Visible below: it reads false while the form itself is hidden (before the first Show)
        var buttons = _kind != Kind.Info && !(_kind == Kind.Restart && _failed);
        _primary.Visible = buttons;
        _secondary.Visible = buttons && _showSecondary;
        _third.Visible = buttons && _showThird;
        if (buttons)
        {
            // the buttons as wide as their text needs (German and Spanish are longer), right-aligned
            var row = bottom + S(6);
            var primaryWidth = ButtonWidth(_primary, 112);
            _primary.Bounds = new Rectangle(width - pad - primaryWidth, row, primaryWidth, S(32));
            var rowLeft = _primary.Left;
            if (_showSecondary)
            {
                var secondaryWidth = ButtonWidth(_secondary, 88);
                _secondary.Bounds = new Rectangle(_primary.Left - S(8) - secondaryWidth, row, secondaryWidth, S(32));
                rowLeft = _secondary.Left;
            }
            if (_showThird)
            {
                // in the row, left of the buttons, when it fits there (from the text's left edge); else a full-width
                // line between the text and the buttons, wrapped if need be - never clipped, never over the mascot
                var oneLine = TextRenderer.MeasureText(_third.Text, _third.Font);
                var room = rowLeft - S(8) - (left - S(4));
                if (oneLine.Width + S(12) <= room)
                {
                    _third.Bounds = new Rectangle(left - S(4), row + (S(32) - S(26)) / 2, oneLine.Width + S(12), S(26));
                }
                else
                {
                    var wrapped = TextRenderer.MeasureText(_third.Text, _third.Font, new Size(textWidth, 0), TextFormatFlags.WordBreak);
                    _third.Bounds = new Rectangle(left - S(4), bottom + S(2), textWidth + S(4), Math.Max(S(26), wrapped.Height + S(8)));
                    row = _third.Bottom + S(6);
                    _primary.Top = row;
                    _secondary.Top = row;
                }
            }
            bottom = row + S(32);
        }
        ClientSize = new Size(width, bottom + pad);
        var area = Screen.PrimaryScreen?.WorkingArea ?? Screen.GetWorkingArea(Point.Empty);
        Location = new Point(area.Right - Width - S(12), area.Bottom - Height - S(12));
        Invalidate(true);
        if (!Visible)
            Show();
        ScheduleTick();
    }

    /// <summary>
    /// The timer runs only while something on the card changes: each second in the final countdown and for a notice
    /// (it closes itself), and once a minute - when the minutes left change - for the planned time's "(in 1 h 14 min)".
    /// </summary>
    private void ScheduleTick()
    {
        _tick.Stop();
        if (_kind == Kind.Info || (_kind == Kind.Restart && _command.Countdown))
        {
            _tick.Interval = 1000;
            _tick.Start();
        }
        else if (_kind == Kind.Restart && !string.IsNullOrEmpty(_when.Text) && _command.RestartAt is { } at)
        {
            // the span is rounded up to the minute: it changes when the time left passes a whole minute
            var left = (at - DateTimeOffset.UtcNow).TotalMilliseconds;
            var next = left > 0 ? left % 60_000 : 60_000;
            _tick.Interval = (int)Math.Clamp(next + 250, 1000, 60_250);
            _tick.Start();
        }
    }

    /// <summary>A button's width: its text and some room, at least <paramref name="min"/> (at 96 DPI)</summary>
    private int ButtonWidth(Button button, int min) =>
        Math.Max(S(min), TextRenderer.MeasureText(button.Text, button.Font).Width + S(28));

    private void UpdateWhen()
    {
        if (_command.RestartAt is not { } at)
        {
            _when.Text = "";
            return;
        }
        _when.Text = _command.Countdown
            ? _text.RestartingIn(at, DateTimeOffset.UtcNow)
            : _text.PlannedFor(at, DateTimeOffset.UtcNow);
    }

    private void Tick()
    {
        if (_kind == Kind.Info)
        {
            if (DateTime.UtcNow >= _infoUntil) Dismiss();
            return;
        }
        if (_kind != Kind.Restart || string.IsNullOrEmpty(_when.Text))
            return;
        var height = _when.Height;
        UpdateWhen();
        // the line may wrap differently ("in 1 Tag 3 Std."): lay the card out again then
        var size = TextRenderer.MeasureText(_when.Text, _when.Font, new Size(_when.Width, 0), TextFormatFlags.WordBreak);
        if (size.Height + S(2) != height)
            Present();
        else if (!_command.Countdown)
            ScheduleTick();
    }

    private void Primary()
    {
        if (_kind == Kind.Consent)
        {
            Answer(new ToastAnswer { Type = "consent", Allow = true, RequestId = _command.RequestId });
            CloseAnswered();
            return;
        }
        if (_kind == Kind.Sharing)
        {
            Answer(new ToastAnswer { Type = "stop_sharing" });
            CloseAnswered();
            return;
        }
        Answer(new ToastAnswer { Type = "restart_now" });
        _primary.Enabled = _secondary.Enabled = _third.Enabled = false;
    }

    /// <summary>"Restart later myself": the agent answers with the card that says what it means</summary>
    private void Third()
    {
        if (_kind != Kind.Restart || _command.Countdown)
            return;
        _third.Enabled = false;
        Answer(new ToastAnswer { Type = "leave_to_user" });
    }

    private void Secondary()
    {
        if (_kind == Kind.Consent)
        {
            Answer(new ToastAnswer { Type = "consent", Allow = false, RequestId = _command.RequestId });
            CloseAnswered();
            return;
        }
        if (_steps.Items.Count > 0)
        {
            // above the button when the card sits at the bottom of the screen and the menu would not fit below
            var below = _secondary.PointToScreen(new Point(0, _secondary.Height));
            var area = Screen.FromControl(this).WorkingArea;
            var size = _steps.GetPreferredSize(Size.Empty);
            _steps.Show(below.Y + size.Height > area.Bottom ? new Point(below.X, below.Y - _secondary.Height - size.Height) : below);
        }
    }

    private void Dismiss()
    {
        if (_kind == Kind.Restart && _command.Countdown)
            return;
        Close();
    }

    private void Answer(ToastAnswer answer)
    {
        _answered = true;
        Answered?.Invoke(answer);
        // a postpone takes the toast away: the agent shows it again for the final countdown
        if (answer.Type == "postpone")
            CloseAnswered();
    }

    private void CloseAnswered()
    {
        _answered = true;
        _agentClose = true;   // not a dismissal: the answer is sent already
        Close();
    }

    /// <summary>The green restart icon: a circular arrow</summary>
    private void PaintRestartIcon(object? sender, PaintEventArgs e)
    {
        var box = ((Control)sender!).ClientRectangle;
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        var stroke = Math.Max(2f, box.Width / 9f);
        var inset = stroke + 1;
        var ring = new RectangleF(inset, inset, box.Width - 2 * inset, box.Height - 2 * inset);
        using var pen = new Pen(_theme.Green, stroke) { StartCap = LineCap.Round, EndCap = LineCap.Round };
        g.DrawArc(pen, ring, -60, 300);
        // the arrow head at the arc's open end (top right)
        var cx = ring.X + ring.Width / 2;
        var cy = ring.Y + ring.Height / 2;
        var r = ring.Width / 2;
        var end = new PointF(cx + r * (float)Math.Cos(-Math.PI / 3), cy + r * (float)Math.Sin(-Math.PI / 3));
        var size = stroke * 2.2f;
        using var brush = new SolidBrush(_theme.Green);
        g.FillPolygon(brush, new[]
        {
            new PointF(end.X + size * 0.6f, end.Y - size * 0.9f),
            new PointF(end.X + size * 0.7f, end.Y + size * 0.5f),
            new PointF(end.X - size * 0.6f, end.Y + size * 0.1f),
        });
    }

    /// <summary>The mascot: the embedded toast-mascot.png (one resource to swap), else the EXE's icon</summary>
    private static Image? LoadMascot()
    {
        try
        {
            var assembly = typeof(ToastForm).Assembly;
            using var stream = assembly.GetManifestResourceStream("OctofleetScreenHelper.Assets.toast-mascot.png")
                               ?? assembly.GetManifestResourceStream("OctofleetScreenHelper.Assets.octofleet.ico");
            if (stream == null) return null;
            using var image = Image.FromStream(stream);
            return new Bitmap(image);
        }
        catch
        {
            return null;
        }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            SystemEvents.UserPreferenceChanged -= OnUserPreferenceChanged;
            _tick.Dispose();
            _steps.Dispose();
            _mascot.Image?.Dispose();
        }
        base.Dispose(disposing);
    }

    /// <summary>
    /// The Later menu drawn by hand in the card's theme - the background, the hover, the text and the border - so no
    /// part of Windows' own menu (or the visual style's) shows through; light or dark with the card.
    /// </summary>
    private sealed class CardMenuRenderer(Func<CardTheme> theme) : ToolStripRenderer
    {
        protected override void OnRenderToolStripBackground(ToolStripRenderEventArgs e)
        {
            using var brush = new SolidBrush(theme().MenuBack);
            e.Graphics.FillRectangle(brush, e.AffectedBounds);
        }

        protected override void OnRenderToolStripBorder(ToolStripRenderEventArgs e)
        {
            using var pen = new Pen(theme().Edge);
            var r = e.ToolStrip.ClientRectangle;
            e.Graphics.DrawRectangle(pen, 0, 0, r.Width - 1, r.Height - 1);
        }

        protected override void OnRenderImageMargin(ToolStripRenderEventArgs e) { }

        protected override void OnRenderMenuItemBackground(ToolStripItemRenderEventArgs e)
        {
            var t = theme();
            var r = new Rectangle(Point.Empty, e.Item.Size);
            using var brush = new SolidBrush(e.Item.Selected && e.Item.Enabled ? t.MenuHover : t.MenuBack);
            e.Graphics.FillRectangle(brush, r);
            if (e.Item.Selected && e.Item.Enabled)
            {
                // the Windows 11 accent stripe on the left, in the card's purple
                using var accent = new SolidBrush(CardTheme.Purple);
                e.Graphics.FillRectangle(accent, 0, r.Height / 4, 3, r.Height / 2);
            }
        }

        protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e)
        {
            var t = theme();
            e.TextColor = e.Item.Enabled ? t.Strong : t.Muted;
            e.TextFont = e.Item.Font;
            base.OnRenderItemText(e);
        }

        protected override void OnRenderSeparator(ToolStripSeparatorRenderEventArgs e)
        {
            using var pen = new Pen(theme().Edge);
            var y = e.Item.Height / 2;
            e.Graphics.DrawLine(pen, 8, y, e.Item.Width - 8, y);
        }
    }

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);
}
