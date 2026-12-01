using System;
using System.Collections.Generic;
using System.Reflection;

namespace SsjjRisk { internal static class Loader { public static void Log(string message) { } } }
namespace UnityEngine.UI { public class Text { public bool enabled { get; set; } = true; } }
namespace Assets.Sources.Modules.Ui.UiEventCondition
{
    public static class UiIEventCondition { public static int Get_uiMyPlayer_Team() => 1; }
}

public class FakeObject
{
    public FakeTransform transform { get; } = new FakeTransform();
    public bool activeSelf { get; private set; } = true;
    public void SetActive(bool value) => activeSelf = value;
}

public class FakeTransform
{
    public FakeObject gameObject { get; set; }
    public Dictionary<string, FakeTransform> Children { get; } = new Dictionary<string, FakeTransform>();
    public UnityEngine.UI.Text Text { get; set; }
    public FakeTransform Find(string path) => Children.TryGetValue(path, out var child) ? child : null;
    public object GetComponent(Type type) => type == typeof(UnityEngine.UI.Text) ? Text : null;
}

public class FakePlayerData { public int Team; }
public class FakeBasicInfo { public FakePlayerData Current = new FakePlayerData(); }
public class FakePlayer { public FakeBasicInfo basicInfo = new FakeBasicInfo(); }
public class HpBarName { private bool _isFriendly; public HpBarName(bool friendly) => _isFriendly = friendly; }
public class FakeHpBar { private readonly List<object> _updateList = new List<object>(); public FakeHpBar(bool friendly) => _updateList.Add(new HpBarName(friendly)); }
public class FakeImage { public bool enabled { get; set; } = true; }
public class FakeLoading { public FakeImage Back = new FakeImage(); public FakeImage RpgBack = new FakeImage(); }

public static class Program
{
    private static void Check(bool condition, string message)
    {
        if (!condition) throw new Exception(message);
    }

    private static object Invoke(string name, params object[] args)
    {
        var method = typeof(SsjjRisk.VisualCleanse).GetMethod(name, BindingFlags.NonPublic | BindingFlags.Static);
        return method.Invoke(null, args);
    }

    public static void Main()
    {
        Check((bool)Invoke("ReadEnabled", "{\"bomb_sites\": true}", "bomb_sites"), "enabled config");
        Check(!(bool)Invoke("ReadEnabled", "{}", "bomb_sites"), "default config");

        var site = new FakeObject();
        var disk = new FakeObject();
        var marker = new FakeObject();
        disk.transform.gameObject = disk;
        marker.transform.gameObject = marker;
        site.transform.Children["GameObject"] = disk.transform;
        site.transform.Children["Canvas/Point"] = marker.transform;
        Invoke("HideBombSite", site);
        Check(!disk.activeSelf && !marker.activeSelf, "site visual children must be hidden");
        Check(site.activeSelf, "site parent must remain active for planting logic");

        var hp = new FakeObject();
        var screenName = new FakeTransform { Text = new UnityEngine.UI.Text() };
        var worldName = new FakeTransform { Text = new UnityEngine.UI.Text() };
        hp.transform.Children["ScreenSpace/NameText"] = screenName;
        hp.transform.Children["WorldSpace/NameText"] = worldName;
        var ally = new FakePlayer();
        ally.basicInfo.Current.Team = 2;
        Invoke("HideTeammateName", new FakeHpBar(true), ally, hp);
        Check(!screenName.Text.enabled && !worldName.Text.enabled, "ally names hidden");
        screenName.Text.enabled = worldName.Text.enabled = true;
        ally.basicInfo.Current.Team = 1;
        Invoke("HideTeammateName", new FakeHpBar(false), ally, hp);
        Check(!screenName.Text.enabled && !worldName.Text.enabled, "same-team names hidden without friendly flag");
        screenName.Text.enabled = worldName.Text.enabled = true;
        var enemy = new FakePlayer();
        enemy.basicInfo.Current.Team = 2;
        Invoke("HideTeammateName", new FakeHpBar(false), enemy, hp);
        Check(screenName.Text.enabled && worldName.Text.enabled, "enemy names preserved");

        var loading = new FakeLoading();
        Invoke("HideLoadingBackground", loading);
        Check(!loading.Back.enabled && !loading.RpgBack.enabled, "both loading backgrounds hidden");
        Console.WriteLine("VisualCleanse: site visuals, ally names and loading backgrounds OK");
    }
}
