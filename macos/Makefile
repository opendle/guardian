# macos tasks. Owner: mac agent. Keep these target names: the root Makefile calls them.

DEV_ID      := io.github.tubededentifrice.ParentalControl.dev
BUILD       := build
DERIVED     := $(BUILD)/DerivedData
PACKAGES    := $(BUILD)/SourcePackages
XCODEBUILD  := xcodebuild -project ParentalControl.xcodeproj -scheme ParentalControl -derivedDataPath $(DERIVED) \
               -clonedSourcePackagesDirPath $(PACKAGES) -destination 'platform=macOS'
DEV_APP     := $(DERIVED)/Build/Products/Debug/Guardian Dev.app
SWIFT_DIRS  := PCKit PCKitTests ParentalControl

.PHONY: setup gen dev run-dev build-dev snapshots test lint fmt build extension bump release sparkle-keys clean-dev-state clean

setup:
	@command -v xcodegen >/dev/null || { echo "xcodegen missing: brew install xcodegen"; exit 1; }
	$(MAKE) gen

gen:
	xcodegen generate --quiet

# Regenerate on every build: cheap, and picks up added or removed files.
ParentalControl.xcodeproj: FORCE
	@xcodegen generate --quiet --use-cache

FORCE:

build-dev: ParentalControl.xcodeproj
	$(XCODEBUILD) -configuration Debug -quiet build

# Foreground run of the dev build. Ctrl-C sends `stopping` (signal). Never registers the LaunchAgent.
dev run-dev: build-dev
	"$(DEV_APP)/Contents/MacOS/Parental Control Dev"

# Renders kid-facing and setup screens offscreen (the behind-window blur is replaced by sample content).
snapshots: build-dev
	rm -rf $(BUILD)/snapshots
	PC_SNAPSHOT_DIR="$(CURDIR)/$(BUILD)/snapshots" "$(DEV_APP)/Contents/MacOS/Parental Control Dev"
	@echo "snapshots: $(BUILD)/snapshots"

test: ParentalControl.xcodeproj
	$(XCODEBUILD) -configuration Debug -quiet test

lint:
	xcrun swift-format lint --strict --recursive $(SWIFT_DIRS)

fmt:
	xcrun swift-format format --in-place --recursive $(SWIFT_DIRS)

# Builds the extension if its toolchain is ready; the app embeds ../extension/dist when it exists.
extension:
	-$(MAKE) -C ../extension build

build: ParentalControl.xcodeproj extension
	$(XCODEBUILD) -configuration Release -quiet build

BUMP        ?= patch

bump:
	scripts/bump-version.sh "$(BUMP)"

release: ParentalControl.xcodeproj
	scripts/release.sh

# One time, on the parent Mac: creates the Sparkle EdDSA key in the login Keychain and prints the public key.
sparkle-keys: ParentalControl.xcodeproj
	$(XCODEBUILD) -resolvePackageDependencies -quiet
	"$(PACKAGES)/artifacts/sparkle/Sparkle/bin/generate_keys"

clean-dev-state:
	-pkill -x "Parental Control Dev"
	rm -rf "$(HOME)/Library/Application Support/$(DEV_ID)" "$(HOME)/Library/Caches/$(DEV_ID)" \
	       "$(HOME)/Library/HTTPStorages/$(DEV_ID)" "$(HOME)/Library/Saved Application State/$(DEV_ID).savedState"
	-defaults delete $(DEV_ID) 2>/dev/null
	rm -f "$(HOME)/Library/Preferences/$(DEV_ID).plist"
	-security delete-generic-password -s $(DEV_ID) -a device_token >/dev/null 2>&1

clean:
	rm -rf $(BUILD) ParentalControl.xcodeproj
