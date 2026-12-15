import { Music2 } from "lucide-react";
import { AuthedImage } from "@/components/authed-image";

/**
 * A beat's cover art as a small tile, read from the upload that stored it.
 * Without one (none was added, or it's been cleared) it shows the music note.
 * Overview's upload rows and Library's beat rows both use it.
 */
export function CoverThumb({ uploadId, alt }: { uploadId: number | null | undefined; alt: string }) {
  return (
    <div className="h-9 w-9 rounded-lg bg-sunken shadow-pressed flex items-center justify-center shrink-0 overflow-hidden">
      <AuthedImage
        src={uploadId ? `/uploads/${uploadId}/artwork` : null}
        alt={alt}
        className="h-full w-full object-cover"
        fallback={<Music2 className="h-4 w-4 text-zinc-500" />}
      />
    </div>
  );
}
