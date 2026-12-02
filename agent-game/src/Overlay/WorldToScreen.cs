using System.Numerics;
using SsjjOverlay.Models;

namespace SsjjOverlay.Overlay;

public static class WorldToScreen
{
    public static bool TryProject(
        Vector3 worldPos,
        CameraState camera,
        int viewportWidth,
        int viewportHeight,
        out Vector2 screenPos)
    {
        screenPos = Vector2.Zero;
        if (!camera.IsValid || viewportWidth <= 0 || viewportHeight <= 0)
            return false;

        Matrix4x4 m = camera.ViewProjection;
        float clipX, clipY, clipW;

        if (camera.IsRowMajor)
        {
            clipX = worldPos.X * m.M11 + worldPos.Y * m.M12 + worldPos.Z * m.M13 + m.M14;
            clipY = worldPos.X * m.M21 + worldPos.Y * m.M22 + worldPos.Z * m.M23 + m.M24;
            clipW = worldPos.X * m.M41 + worldPos.Y * m.M42 + worldPos.Z * m.M43 + m.M44;
        }
        else
        {
            clipX = worldPos.X * m.M11 + worldPos.Y * m.M21 + worldPos.Z * m.M31 + m.M41;
            clipY = worldPos.X * m.M12 + worldPos.Y * m.M22 + worldPos.Z * m.M32 + m.M42;
            clipW = worldPos.X * m.M14 + worldPos.Y * m.M24 + worldPos.Z * m.M34 + m.M44;
        }

        if (clipW < 0.001f)
            return false;

        float invW = 1.0f / clipW;
        float ndcX = clipX * invW;
        float ndcY = clipY * invW;

        float sx = (viewportWidth * 0.5f) * (1.0f + ndcX);
        float sy = (viewportHeight * 0.5f) * (1.0f - ndcY);

        if (float.IsNaN(sx) || float.IsNaN(sy) || float.IsInfinity(sx) || float.IsInfinity(sy))
            return false;

        screenPos = new Vector2(sx, sy);
        return sx >= -viewportWidth * 0.25f && sx <= viewportWidth * 1.25f &&
               sy >= -viewportHeight * 0.25f && sy <= viewportHeight * 1.25f;
    }
}
