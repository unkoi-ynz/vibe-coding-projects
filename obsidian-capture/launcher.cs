using System;
using System.Diagnostics;
using System.IO;

internal static class Program
{
    [STAThread]
    private static void Main(string[] args)
    {
        string appRoot = AppDomain.CurrentDomain.BaseDirectory;
        string scriptPath = Path.Combine(appRoot, "ObsidianQuickCapture.ps1");
        string powershellPath = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.System),
            @"WindowsPowerShell\v1.0\powershell.exe"
        );

        if (!File.Exists(scriptPath))
        {
            System.Windows.Forms.MessageBox.Show(
                "找不到 ObsidianQuickCapture.ps1，请保持应用文件完整。",
                "Obsidian Quick Capture",
                System.Windows.Forms.MessageBoxButtons.OK,
                System.Windows.Forms.MessageBoxIcon.Error
            );
            return;
        }

        ProcessStartInfo startInfo = new ProcessStartInfo
        {
            FileName = powershellPath,
            Arguments = "-NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" +
                scriptPath + "\"",
            WorkingDirectory = appRoot,
            UseShellExecute = false,
            CreateNoWindow = true,
            WindowStyle = ProcessWindowStyle.Hidden
        };

        Process.Start(startInfo);
    }
}
