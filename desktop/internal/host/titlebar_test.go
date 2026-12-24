package host

import (
	"image/color"
	"testing"

	"github.com/egoist/mygo"
)

// 隐藏标题栏后，窗口控制按钮浮在页面自绘顶栏上：页面底色是深色时按钮必须
// 用浅色字形（ThemeDark），浅色底用深色字形（ThemeLight），没有 theme-color
// 时交回系统外观（ThemeSystem）。
func TestWindowButtonsThemeFollowsPageBackground(t *testing.T) {
	cases := []struct {
		name string
		c    color.NRGBA
		ok   bool
		want mygo.ThemeSource
	}{
		{name: "paper", c: color.NRGBA{R: 0xF8, G: 0xF8, B: 0xF7, A: 0xFF}, ok: true, want: mygo.ThemeLight},
		{name: "clean", c: color.NRGBA{R: 0xFA, G: 0xFA, B: 0xFA, A: 0xFF}, ok: true, want: mygo.ThemeLight},
		{name: "sage", c: color.NRGBA{R: 0xF1, G: 0xF5, B: 0xF2, A: 0xFF}, ok: true, want: mygo.ThemeLight},
		{name: "ink", c: color.NRGBA{R: 0x14, G: 0x14, B: 0x14, A: 0xFF}, ok: true, want: mygo.ThemeDark},
		{name: "no theme color", ok: false, want: mygo.ThemeSystem},
	}
	for _, tc := range cases {
		if got := ButtonsThemeFor(tc.c, tc.ok); got != tc.want {
			t.Errorf("%s: ButtonsThemeFor = %q, want %q", tc.name, got, tc.want)
		}
	}
}
