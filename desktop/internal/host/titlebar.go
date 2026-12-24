package host

import (
	"image/color"
	"math"

	"github.com/egoist/mygo"
)

// WindowTitleBarHeight is the height of the top bar the page draws in place of
// the native title bar (#1276), in DIPs. It matches the calm 48px top bar of the
// frontend, and the compact 36px bars grow to it through --mygo-titlebar-height.
const WindowTitleBarHeight = 48

// ButtonsThemeFor picks the hidden-title-bar window controls' theme from the
// page's <meta name="theme-color"> background: dark doesn't have to match the
// OS appearance, because 知返's 深色 theme is chosen on its own. Without a
// theme color, ThemeSystem keeps MyGo's default (follow the app appearance).
func ButtonsThemeFor(c color.NRGBA, ok bool) mygo.ThemeSource {
	if !ok {
		return mygo.ThemeSystem
	}
	if relativeLuminance(c) < 0.5 {
		return mygo.ThemeDark
	}
	return mygo.ThemeLight
}

// relativeLuminance is the WCAG 2.x luminance of an sRGB color.
func relativeLuminance(c color.NRGBA) float64 {
	linear := func(v uint8) float64 {
		s := float64(v) / 255
		if s <= 0.03928 {
			return s / 12.92
		}
		return math.Pow((s+0.055)/1.055, 2.4)
	}
	return 0.2126*linear(c.R) + 0.7152*linear(c.G) + 0.0722*linear(c.B)
}

// FollowPageTheme keeps the hidden-title-bar window controls readable when
// the page switches between light and dark themes. The page owns the value
// (<meta name="theme-color">), MyGo reports it from its bridge, and this is the
// only place that turns it into a buttons theme.
func (m MainWindow) FollowPageTheme(window *mygo.Window) {
	if window == nil {
		return
	}
	page := window.Page()
	if page == nil {
		return
	}
	apply := func(c color.NRGBA, ok bool) {
		window.SetWindowButtonsTheme(ButtonsThemeFor(c, ok))
	}
	page.OnThemeColorChanged(apply)
	apply(page.ThemeColor())
}
