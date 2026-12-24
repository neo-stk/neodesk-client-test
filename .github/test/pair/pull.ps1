# Takes the files another computer offers straight from the clipboard's data object, as a program does. pull.ps1 <folder>
param([string]$to)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -ReferencedAssemblies System.Windows.Forms -TypeDefinition @'
using System; using System.IO; using System.Runtime.InteropServices; using System.Runtime.InteropServices.ComTypes; using System.Text; using System.Windows.Forms;
public static class Pull {
  [DllImport("kernel32.dll")] static extern IntPtr GlobalLock(IntPtr h); [DllImport("kernel32.dll")] static extern bool GlobalUnlock(IntPtr h); [DllImport("kernel32.dll")] static extern UIntPtr GlobalSize(IntPtr h);
  [DllImport("ole32.dll")] static extern void ReleaseStgMedium(ref STGMEDIUM m);
  [DllImport("ole32.dll")] static extern int OleGetClipboard(out System.Runtime.InteropServices.ComTypes.IDataObject o);
  static byte[] Mem(IntPtr h) { var p = GlobalLock(h); var b = new byte[(int)GlobalSize(h)]; Marshal.Copy(p, b, 0, b.Length); GlobalUnlock(h); return b; }
  public static string Run(string to) {
    System.Runtime.InteropServices.ComTypes.IDataObject o; int hr = OleGetClipboard(out o); if (hr != 0) return "OleGetClipboard " + hr.ToString("x");
    var log = new StringBuilder();
    var f = new FORMATETC { cfFormat = (short)DataFormats.GetFormat("FileGroupDescriptorW").Id, dwAspect = DVASPECT.DVASPECT_CONTENT, lindex = -1, tymed = TYMED.TYMED_HGLOBAL };
    STGMEDIUM m; o.GetData(ref f, out m); var d = Mem(m.unionmember); ReleaseStgMedium(ref m);
    int n = BitConverter.ToInt32(d, 0); log.Append(n + " entries;");
    for (int i = 0; i < n; i++) {
      int at = 4 + i * 592; string name = Encoding.Unicode.GetString(d, at + 72, 520); name = name.Substring(0, name.IndexOf('\0'));
      uint attr = BitConverter.ToUInt32(d, at + 36); uint size = BitConverter.ToUInt32(d, at + 68); string path = Path.Combine(to, name);
      if ((attr & 0x10) != 0) { Directory.CreateDirectory(path); continue; }
      Directory.CreateDirectory(Path.GetDirectoryName(path));
      if (size == 0) { File.WriteAllBytes(path, new byte[0]); continue; }
      var c = new FORMATETC { cfFormat = (short)DataFormats.GetFormat("FileContents").Id, dwAspect = DVASPECT.DVASPECT_CONTENT, lindex = i, tymed = TYMED.TYMED_ISTREAM };
      try { o.GetData(ref c, out m); } catch (Exception e) { log.Append(" " + name + ": " + e.Message); continue; }
      using (var w = File.Create(path)) {
        if (m.tymed == TYMED.TYMED_ISTREAM) { var s = (IStream)Marshal.GetObjectForIUnknown(m.unionmember); var b = new byte[65536]; IntPtr r = Marshal.AllocHGlobal(4); while (true) { s.Read(b, b.Length, r); int k = Marshal.ReadInt32(r); if (k <= 0) break; w.Write(b, 0, k); } Marshal.FreeHGlobal(r); }
        else { var b = Mem(m.unionmember); w.Write(b, 0, b.Length); } }
      ReleaseStgMedium(ref m);
    }
    return log.ToString();
  }
}
'@
New-Item -ItemType Directory -Force $to | Out-Null
[Pull]::Run($to)
