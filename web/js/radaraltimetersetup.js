/**
 * This file is part of RB.
 *
 * Copyright (C) 2026 XIAPROJECTS SRL
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU Affero General Public License as published
 * by the Free Software Foundation, version 3.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
 * GNU Affero General Public License for more details.
 *
 * You should have received a copy of the GNU Affero General Public License
 * along with this program. If not, see <https://www.gnu.org/licenses/>.
 *
 * radaraltimetersetup.js: the setup page of rb-radar-altimeter (docs/web-plate.md):
 * raltenable, raltcallouts, SOURCE, the display's voice flag, ZERO, TESTCALL.
 * The bridge and the command procedure are radaraltimeterLink() of
 * radaraltimeter.js, which RB-01 loads at start-up with every addon.
 */

function RadaraltimetersetupCtrl($rootScope, $scope, $state, $http, $interval) {

    const name = "radaraltimetersetup";
    const controllerName = String(name).charAt(0).toLocaleUpperCase() + String(name).slice(1) + "Ctrl";
    const VOICE_FLAG = "Display_Audio_Agl_Enabled";   // switchboard.js AUDIO_STATUS_AGL, default on
    const CMD = { ZERO: 2, TESTCALL: 3, SOURCE: 4 };

    $scope.heights = RADARALTIMETER_HEIGHTS.slice();
    $scope.testHeight = 40;

    $scope.keypadFocus = new KeypadFocus($scope, $state, name);
    const link = radaraltimeterLink($scope, $http, $state, controllerName, null);

    $scope.statusClass = function () {
        if (!$scope.alive) {
            return "radaraltimetersetupStatusLost";
        }
        return ["radaraltimetersetupStatusStopped", "radaraltimetersetupStatusRunning", "radaraltimetersetupStatusFault",
            "radaraltimetersetupStatusFault", "radaraltimetersetupStatusStopped"][Math.round($scope.bridge.raltstatus)] || "";
    };

    function voiceFlag() {
        const v = typeof localDisplayGetFlag === "function" ? localDisplayGetFlag(VOICE_FLAG)
            : window.localStorage.getItem(VOICE_FLAG);
        return v != "false";        // never written means on, as in switchboard.js
    }
    $scope.voiceOn = voiceFlag();
    $scope.toggleVoice = function () {
        window.localStorage.setItem(VOICE_FLAG, !voiceFlag());
        $scope.voiceOn = voiceFlag();
    };

    $scope.inFlight = function () {
        const s = window.situation;
        return !s || !(s.GPSGroundSpeed < 5);
    };

    $scope.nextSource = function () {
        const cur = Math.round($scope.bridge.raltsource || 0);
        $scope.send(CMD.SOURCE, (cur + 1) % 4);
    };
    $scope.zero = function () { $scope.send(CMD.ZERO, 0); };
    $scope.nextTestHeight = function () {
        const i = $scope.heights.indexOf($scope.testHeight);
        $scope.testHeight = $scope.heights[(i + 1) % $scope.heights.length];
    };
    $scope.testCall = function () { $scope.send(CMD.TESTCALL, $scope.testHeight); };

    const ticker = $interval(function () {
        link.tick();
        $scope.voiceOn = voiceFlag();
    }, 1000);

    $state.get(name).onEnter = function () { };
    $state.get(name).onExit = function () {
        link.destroy();
    };
    $scope.$on("$destroy", function () {
        $interval.cancel(ticker);
        link.destroy();
    });
}

if (typeof angular !== "undefined") {
    angular.module('appControllers').controller('RadaraltimetersetupCtrl', RadaraltimetersetupCtrl);
}
