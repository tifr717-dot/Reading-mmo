#!/usr/bin/env python3
"""Add the manual local-date picker after the existing X4 Pro transforms."""
from pathlib import Path
import sys

root = Path(sys.argv[1] if len(sys.argv) > 1 else "crossink")

def replace_once(rel, old, new):
    path = root / rel
    source = path.read_text()
    if source.count(old) != 1:
        raise SystemExit(f"Expected exactly one anchor in {rel}: {old!r}")
    path.write_text(source.replace(old, new, 1))

replace_once("lib/hal/HalClock.h",
    "  bool syncFromNTP();",
    """  bool syncFromNTP();

  // Set the local calendar date, keeping the RTC's current time of day.
  bool setLocalDate(uint16_t year, uint8_t month, uint8_t day, uint8_t utcOffsetQuarterHoursBiased);""")

replace_once("lib/hal/HalClock.cpp",
    "bool HalClock::syncFromNTP() {",
    """bool HalClock::setLocalDate(uint16_t year, uint8_t month, uint8_t day,
                            uint8_t utcOffsetQuarterHoursBiased) {
  if (!_available || !isValidDate(year, month, day)) return false;
  // Read fresh hardware time, not the cached minute. Keep seconds as well.
  Rtc::DateTime current;
  if (!_sdkRtc.now(current) || current.hour >= 24 || current.minute >= 60 ||
      current.second >= 60) return false;
  if (utcOffsetQuarterHoursBiased > 104) utcOffsetQuarterHoursBiased = 104;
  const int offset = (static_cast<int>(utcOffsetQuarterHoursBiased) - 48) * 15;
  const int localMinutes = current.hour * 60 + current.minute + offset;
  const int dayDelta = localMinutes < 0 ? -1 : (localMinutes >= 1440 ? 1 : 0);
  // The chosen date is local, but the physical RTC stores UTC.
  adjustDateByDays(year, month, day, -dayDelta);
  if (!isValidDate(year, month, day)) return false;

  // Gregorian weekday, Sunday=1, matching the existing NTP setter.
  static constexpr int monthOffsets[] = {0,3,2,5,0,3,5,1,4,6,2,4};
  const int y = year - (month < 3 ? 1 : 0);
  const uint8_t weekday = static_cast<uint8_t>(
      (y + y/4 - y/100 + y/400 + monthOffsets[month-1] + day) % 7 + 1);
  return writeDateTimeToRTC(year, month, day, weekday, current.hour, current.minute, current.second);
}

bool HalClock::syncFromNTP() {""")

replace_once("src/activities/settings/SettingsActivity.h",
    "  ClockSync,",
    "  ClockSync,\n  ManualDate,")
replace_once("src/activities/settings/SettingsActivity.cpp",
    '#include "ClockSyncActivity.h"',
    '#include "ClockSyncActivity.h"\n#include "ManualDateActivity.h"')
replace_once("src/activities/settings/SettingsActivity.cpp",
    "      case SettingAction::ClockSync:",
    """      case SettingAction::ManualDate:
        startActivityForResult(std::make_unique<ManualDateActivity>(renderer, mappedInput), resultHandler);
        break;
      case SettingAction::ClockSync:""")
replace_once("src/SettingsList.h",
    "    settings.push_back(SettingInfo::Action(StrId::STR_CLOCK_SYNC_NOW, SettingAction::ClockSync));",
    """    settings.push_back(SettingInfo::Action(StrId::STR_MANUAL_DATE, SettingAction::ManualDate));
    settings.push_back(SettingInfo::Action(StrId::STR_CLOCK_SYNC_NOW, SettingAction::ClockSync));""")
with (root / "lib/I18n/translations/english.yaml").open("a") as f:
    f.write('\nSTR_MANUAL_DATE: "Set Date Manually"\n')

(root / "src/activities/settings/ManualDateActivity.h").write_text(r"""#pragma once

#include "activities/Activity.h"

class ManualDateActivity final : public Activity {
 public:
  ManualDateActivity(GfxRenderer& renderer, MappedInputManager& mappedInput)
      : Activity("ManualDate", renderer, mappedInput) {}
  void onEnter() override;
  void loop() override;
  void render(RenderLock&&) override;
  bool preventAutoSleep() override { return true; }

 private:
  int year = 2000, month = 1, day = 1;
  int selected = 0;
  const char* notice = "";
  void adjust(int field, int delta);
  void save();
};
""")
(root / "src/activities/settings/ManualDateActivity.cpp").write_text(r"""#include "ManualDateActivity.h"

#include <GfxRenderer.h>
#include <HalClock.h>
#include <algorithm>
#include <cstdio>

#include "CrossPointSettings.h"
#include "MappedInputManager.h"
#include "components/TouchHeaderBackButton.h"
#include "components/UITheme.h"
#include "fontIds.h"

namespace {
int monthDays(int y, int m) {
  static constexpr int days[] = {31,28,31,30,31,30,31,31,30,31,30,31};
  return days[m - 1] + (m == 2 && y % 4 == 0 && (y % 100 != 0 || y % 400 == 0));
}
constexpr int top = 120;
constexpr int rowHeight = 90;
constexpr int saveTop = top + rowHeight * 3 + 26;
constexpr int saveHeight = 64;
}

void ManualDateActivity::onEnter() {
  Activity::onEnter();
  char date[32] = {};
  int y, m, d;
  if (halClock.formatDate(date, sizeof(date), SETTINGS.clockUtcOffsetQ,
                          HalClock::YEAR_MONTH_DAY_NUMERIC, '-') &&
      sscanf(date, "%d-%d-%d", &y, &m, &d) == 3 &&
      y >= 2000 && y <= 2099 && m >= 1 && m <= 12 &&
      d >= 1 && d <= monthDays(y,m)) {
    year = y; month = m; day = d;
  } else {
    notice = "Clock date unavailable; check the values";
  }
  requestUpdate();
}

void ManualDateActivity::adjust(int field, int delta) {
  if (field == 0) year = 2000 + (year - 2000 + delta + 100) % 100;
  else if (field == 1) month = 1 + (month - 1 + delta + 12) % 12;
  else if (field == 2) day = 1 + (day - 1 + delta + monthDays(year,month)) % monthDays(year,month);
  day = std::min(day, monthDays(year,month));
  notice = "";
  requestUpdate();
}

void ManualDateActivity::save() {
#ifndef SIMULATOR
  if (halClock.setLocalDate(year, month, day, SETTINGS.clockUtcOffsetQ)) {
    // Same debounce as a successful manual NTP sync. Ordinary WiFi connection
    // must not silently undo the user-selected date. Explicit Sync Date/Time
    // remains the way back to real time.
    SETTINGS.clockHasBeenSynced = 1;
    SETTINGS.clockDateHasBeenSynced = 1;
    SETTINGS.saveToFile();
    finish();
    return;
  }
#endif
  notice = "Date not saved. Check clock and try again.";
  requestUpdate();
}

void ManualDateActivity::loop() {
  if (TouchHeaderBackButton::wasTapped(mappedInput, renderer) ||
      mappedInput.wasPressed(MappedInputManager::Button::Back)) {
    finish();
    return;
  }
  int x = 0, y = 0;
  const int w = renderer.getScreenWidth();
  if (mappedInput.wasScreenTapped(x,y)) {
    if (y >= top && y < top + 3 * rowHeight) {
      selected = (y - top) / rowHeight;
      if (x < w / 3) adjust(selected,-1);
      else if (x >= 2 * w / 3) adjust(selected,1);
      else requestUpdate();
      return;
    }
    if (y >= saveTop && y < saveTop + saveHeight && x >= 28 && x < w - 28) {
      save();
      return;
    }
  }
  if (mappedInput.wasPressed(MappedInputManager::Button::Confirm)) {
    if (selected == 3) save();
    else { ++selected; requestUpdate(); }
    return;
  }
  if (mappedInput.wasPressed(MappedInputManager::Button::Up) && selected < 3) {
    adjust(selected,1);
    return;
  }
  if (mappedInput.wasPressed(MappedInputManager::Button::Down) && selected < 3) {
    adjust(selected,-1);
    return;
  }
}

void ManualDateActivity::render(RenderLock&&) {
  const int w = renderer.getScreenWidth();
  renderer.clearScreen();
  const Rect header = TouchHeaderBackButton::headerRect(renderer, mappedInput);
  if (mappedInput.hasTouchHardware()) TouchHeaderBackButton::draw(renderer, header, "Set Date Manually", false);
  else GUI.drawHeader(renderer, header, "Set Date Manually");
  renderer.drawCenteredText(UI_10_FONT_ID, 83, "Choose the local date");
  const char* labels[] = {"Year", "Month", "Day"};
  const int values[] = {year,month,day};
  for (int i=0; i<3; ++i) {
    const int y=top+i*rowHeight;
    renderer.drawCenteredText(SMALL_FONT_ID, y+5, labels[i]);
    char value[16];
    snprintf(value,sizeof(value), i==0 ? "%04d" : "%02d",values[i]);
    renderer.drawCenteredText(UI_12_FONT_ID,y+29,value,true,EpdFontFamily::BOLD);
    renderer.drawRect(30,y+18,w/3-38,56,true);
    renderer.drawRect(2*w/3+8,y+18,w/3-38,56,true);
    renderer.drawText(UI_12_FONT_ID, 30+(w/3-38)/2-5,y+31,"-",true,EpdFontFamily::BOLD);
    renderer.drawText(UI_12_FONT_ID, 2*w/3+8+(w/3-38)/2-5,y+31,"+",true,EpdFontFamily::BOLD);
    if (i==selected) renderer.drawRect(w/3,y+20,w/3,53,true);
  }
  renderer.drawRect(28,saveTop,w-56,saveHeight,true);
  if (selected==3) renderer.drawRect(30,saveTop+2,w-60,saveHeight-4,true);
  renderer.drawCenteredText(UI_12_FONT_ID,saveTop+18,"Save Date",true,EpdFontFamily::BOLD);
  renderer.drawCenteredText(SMALL_FONT_ID,saveTop+82,"Keeps the current time of day");
  renderer.drawCenteredText(SMALL_FONT_ID,saveTop+106,"Use Sync Date/Time to restore");
  renderer.drawCenteredText(SMALL_FONT_ID,saveTop+137,notice);
  renderer.displayBuffer();
}
""")
print("Applied manual local RTC date picker; retained explicit NTP sync")
