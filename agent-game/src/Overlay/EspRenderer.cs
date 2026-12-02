using System.Drawing;
using System.Numerics;
using SsjjOverlay.Config;
using SsjjOverlay.Models;

namespace SsjjOverlay.Overlay;

public sealed class EspRenderer : IDisposable
{
    private readonly Pen _enemyPen = new(Color.FromArgb(230, 255, 64, 64), 1.6f);
    private readonly Pen _teamPen = new(Color.FromArgb(200, 64, 180, 255), 1.4f);
    private readonly Brush _hpBgBrush = new SolidBrush(Color.FromArgb(180, 20, 20, 20));
    private readonly Brush _hpFgBrush = new SolidBrush(Color.FromArgb(230, 64, 230, 96));
    private readonly Brush _textBrush = new SolidBrush(Color.White);
    private readonly Brush _hudBgBrush = new SolidBrush(Color.FromArgb(180, 15, 18, 24));
    private readonly Font _font = new("Consolas", 9.0f, FontStyle.Regular);

    public void Render(
        Graphics g,
        int width,
        int height,
        GameSnapshot snapshot,
        EspConfig config,
        string runtimeStatusText,
        bool espEnabled,
        bool aimEnabled)
    {
        DrawStatusHud(g, runtimeStatusText, espEnabled, aimEnabled, snapshot);

        if (!espEnabled || !snapshot.IsValid || !snapshot.Camera.IsValid)
            return;

        foreach (var entity in snapshot.Entities)
        {
            if (!entity.IsAlive || entity.IsLocalPlayer)
                continue;

            bool isTeammate = snapshot.LocalPlayer.IsValid &&
                              entity.Team != TeamId.Unknown &&
                              entity.Team == snapshot.LocalPlayer.Team;
            if (isTeammate && !config.ShowTeammates)
                continue;

            float dist = snapshot.LocalPlayer.IsValid
                ? Vector3.Distance(snapshot.LocalPlayer.WorldPosition, entity.WorldPosition)
                : 0f;

            if (config.MaxDistanceMeters > 0 && dist > config.MaxDistanceMeters)
                continue;

            if (!WorldToScreen.TryProject(entity.WorldPosition, snapshot.Camera, width, height, out var feetScreen) ||
                !WorldToScreen.TryProject(entity.HeadPosition, snapshot.Camera, width, height, out var headScreen))
                continue;

            float boxHeight = MathF.Abs(feetScreen.Y - headScreen.Y);
            if (boxHeight < 4.0f || boxHeight > height * 1.5f)
                continue;

            float boxWidth = boxHeight * 0.48f;
            float left = headScreen.X - boxWidth * 0.5f;
            float top = MathF.Min(headScreen.Y, feetScreen.Y);

            if (config.ShowBoxes)
            {
                g.DrawRectangle(isTeammate ? _teamPen : _enemyPen, left, top, boxWidth, boxHeight);
            }

            if (config.ShowHealthBar && entity.MaxHealth > 0)
            {
                float ratio = Math.Clamp(entity.Health / entity.MaxHealth, 0f, 1f);
                float barX = left - 6f;
                g.FillRectangle(_hpBgBrush, barX, top, 3.5f, boxHeight);
                float fillH = boxHeight * ratio;
                g.FillRectangle(_hpFgBrush, barX, top + (boxHeight - fillH), 3.5f, fillH);
            }

            if (config.ShowDistance)
            {
                string label = $"{dist:0.0}m | {entity.Health:0}";
                g.DrawString(label, _font, _textBrush, left, top + boxHeight + 2f);
            }
        }
    }

    private void DrawStatusHud(Graphics g, string status, bool espEnabled, bool aimEnabled, GameSnapshot snapshot)
    {
        string text = $"[SSJJ Overlay] State: {status} | ESP: {(espEnabled ? "ON" : "OFF")} | AIM: {(aimEnabled ? "ON" : "OFF")} | Entities: {snapshot.Entities.Count}";
        SizeF size = g.MeasureString(text, _font);
        g.FillRectangle(_hudBgBrush, 10, 10, size.Width + 14, size.Height + 8);
        g.DrawString(text, _font, _textBrush, 17, 14);
    }

    public void Dispose()
    {
        _enemyPen.Dispose();
        _teamPen.Dispose();
        _hpBgBrush.Dispose();
        _hpFgBrush.Dispose();
        _textBrush.Dispose();
        _hudBgBrush.Dispose();
        _font.Dispose();
    }
}
