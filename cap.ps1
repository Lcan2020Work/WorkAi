Add-Type -AssemblyName System.Windows.Forms,System.Drawing
~b=[System.Windows.Forms.SystemInformation]::VirtualScreen
~bmp=New-Object System.Drawing.Bitmap ~b.Width,~b.Height
~g=[System.Drawing.Graphics]::FromImage(~bmp)
~g.CopyFromScreen(~b.Location,[System.Drawing.Point]::Empty,~b.Size)
~bmp.Save('E:\WorkAi\sprite_step1_fullscreen.png')
~g.Dispose();~bmp.Dispose()
Write-Output ('saved '+~b.Width+'x'+~b.Height+' at '+~b.X+','+~b.Y)
