using System; using System.Windows.Forms; using System.Diagnostics; using System.IO;
class F : Form {
  int asked = 0; string me = Path.GetFileNameWithoutExtension(Application.ExecutablePath).ToLower();
  protected override void OnFormClosing(FormClosingEventArgs e) {
    asked++;
    string mode = Environment.GetEnvironmentVariable("FAKE_MAYA") ?? "second";
    if (me != "maya") { e.Cancel = true; Hide(); }                       // lives on beside the clock
    else if (mode == "never" || (mode == "second" && asked < 2)) e.Cancel = true;  // the person pressed Cancel in the save question
    base.OnFormClosing(e);
  }
  [STAThread] static void Main() { var f = new F(); f.Text = "Fake"; Application.Run(f); }
}
