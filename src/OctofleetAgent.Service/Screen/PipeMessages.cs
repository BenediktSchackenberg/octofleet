using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

namespace OctofleetAgent.Service.Screen;

/// <summary>
/// Reads whole messages from the screen helper's pipe. The helper writes one JSON message per frame into a
/// message-mode pipe; the service read it with one read of up to 1 MB in byte mode, which returns part of
/// a frame, or two frames together, whenever the frame is larger than what the pipe has ready or the
/// service is slower than the helper - the JSON did not parse and the frame was lost (at "high" quality
/// almost every frame). This reads until the pipe says the message is complete. No Windows calls, so it is
/// tested on any platform with a stream that marks its message ends.
/// </summary>
public static class PipeMessages
{
    /// <summary>A frame message larger than this (base64 JPEG and JSON) is read to its end and dropped.</summary>
    public const int MaxMessageBytes = 32 * 1024 * 1024;

    /// <summary>
    /// One whole message: its bytes; an empty array when it was larger than <paramref name="maxBytes"/>
    /// (dropped, the next message is read normally); null when the pipe closed (also in the middle of one).
    /// </summary>
    public static async Task<byte[]?> ReadMessageAsync(Stream stream, Func<bool> isMessageComplete, byte[] buffer,
        int maxBytes, CancellationToken cancellationToken)
    {
        using var message = new MemoryStream();
        var tooLarge = false;
        while (true)
        {
            var read = await stream.ReadAsync(buffer.AsMemory(), cancellationToken);
            if (read == 0)
                return null;
            if (!tooLarge)
            {
                if (message.Length + read > maxBytes)
                {
                    tooLarge = true;
                    message.SetLength(0);
                }
                else
                {
                    message.Write(buffer, 0, read);
                }
            }
            if (isMessageComplete())
                return tooLarge ? Array.Empty<byte>() : message.ToArray();
        }
    }
}
