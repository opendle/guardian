# ipados tasks. Owner: ipados agent. Keep standard targets: setup gen extension test lint fmt build clean.

BUILD       := build
DERIVED     := $(BUILD)/DerivedData
SWIFT_DIRS  := Guardian GuardianShared SafariExtension GuardianSharedTests

IPAD_SIM_ID := $(shell xcrun simctl list devices available -j | python3 -c 'import json,sys; d=json.load(sys.stdin)["devices"]; ids=[dev["udid"] for devs in d.values() for dev in devs if dev.get("isAvailable") and "iPad" in dev.get("name","")]; print(ids[0] if ids else "")')
SIM_DEST    := $(if $(IPAD_SIM_ID),platform=iOS Simulator$(comma)id=$(IPAD_SIM_ID),generic/platform=iOS Simulator)
comma       := ,

XCODEBUILD  := xcodebuild -project Guardian.xcodeproj -scheme Guardian -derivedDataPath $(DERIVED)

.PHONY: setup gen extension test lint fmt build build-device clean

setup:
	@command -v xcodegen >/dev/null || { echo "xcodegen missing: brew install xcodegen"; exit 1; }
	$(MAKE) gen

gen:
	xcodegen generate --quiet

Guardian.xcodeproj: FORCE
	@xcodegen generate --quiet --use-cache

FORCE:

extension:
	-$(MAKE) -C ../extension build-safari

test: Guardian.xcodeproj
	@test -n "$(IPAD_SIM_ID)" || { echo "No available iPad simulator found. Install an iPadOS simulator runtime in Xcode."; exit 1; }
	$(XCODEBUILD) -configuration Debug -destination 'platform=iOS Simulator,id=$(IPAD_SIM_ID)' -quiet test

lint:
	xcrun swift-format lint --strict --recursive $(SWIFT_DIRS)

fmt:
	xcrun swift-format format --in-place --recursive $(SWIFT_DIRS)

build: Guardian.xcodeproj extension
	$(XCODEBUILD) -configuration Release -sdk iphonesimulator -destination 'generic/platform=iOS Simulator' -quiet build

build-device: Guardian.xcodeproj extension
	$(XCODEBUILD) -configuration Release -sdk iphoneos -destination 'generic/platform=iOS' -quiet build

clean:
	rm -rf $(BUILD) Guardian.xcodeproj
