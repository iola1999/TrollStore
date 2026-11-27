#!/usr/bin/env python3
"""Host ASan+UBSan Objective-C tests for TrollStore RootHelper/uninstall.m safety and error handling."""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]

MOCK_PREFIX = r"""
#import <Foundation/Foundation.h>
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>

/* Stub CoreServices / uicache / TSUtil headers so production uninstall.m compiles directly on macOS host. */
#import "CoreServices.h"

@interface MockPluginProxy : NSObject
@property (nonatomic, copy) NSString *pluginIdentifier;
@property (nonatomic, strong) NSDictionary *pluginKitDictionary;
@property (nonatomic, strong) NSURL *dataContainerURL;
@property (nonatomic, strong) NSDictionary *groupContainerURLs;
@end
@implementation MockPluginProxy
@end

@interface MockAppProxy : NSObject
@property (nonatomic, copy) NSString *bundleIdentifier;
@property (nonatomic, strong) NSURL *bundleURL;
@property (nonatomic, strong) NSURL *dataContainerURL;
@property (nonatomic, strong) NSDictionary *groupContainerURLs;
@property (nonatomic, strong) NSArray *plugInKitPlugins;
@property (nonatomic, assign, getter=isInstalled) BOOL installed;
@end
@implementation MockAppProxy
@end

static NSMutableDictionary<NSString *, MockAppProxy *> *gAppsById;
static NSMutableDictionary<NSString *, MockAppProxy *> *gAppsByPath;
static NSMutableArray<MockAppProxy *> *gEnumeratorApps;
static BOOL gWorkspaceUninstallResult = NO;
static BOOL gRegisterPathUnregisterResult = YES;
static BOOL gDropInstalledOnUnregister = YES;
static NSMutableArray<NSString *> *gEventOrder;
static int gCleanRestrictionsCalls = 0;
static NSMutableArray<NSString *> *gNotifications;

static uint32_t notify_post(const char *name) {
    if (!gNotifications) gNotifications = [NSMutableArray new];
    [gNotifications addObject:[NSString stringWithUTF8String:name]];
    return 0;
}

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wincomplete-implementation"
@implementation LSBundleProxy
- (NSString *)bundleIdentifier { return nil; }
- (NSURL *)dataContainerURL { return nil; }
- (void)setDataContainerURL:(NSURL *)u { (void)u; }
- (NSURL *)bundleContainerURL { return nil; }
- (NSDictionary *)groupContainerURLs { return nil; }
- (NSString *)localizedName { return nil; }
@end

@implementation LSApplicationProxy
+ (instancetype)applicationProxyForIdentifier:(NSString *)identifier {
    return (LSApplicationProxy *)gAppsById[identifier];
}
+ (instancetype)applicationProxyForBundleURL:(NSURL *)bundleURL {
    return (LSApplicationProxy *)gAppsByPath[bundleURL.path];
}
@end

@implementation LSPlugInKitProxy
+ (instancetype)pluginKitProxyForIdentifier:(NSString *)arg1 { (void)arg1; return nil; }
@end

@interface MockEnumerator : NSEnumerator
@property (nonatomic, copy) NSPredicate *predicate;
@property (nonatomic, strong) NSArray *items;
@property (nonatomic, assign) NSUInteger idx;
@end
@implementation MockEnumerator
- (id)nextObject {
    while (self.idx < self.items.count) {
        id obj = self.items[self.idx++];
        if (!self.predicate || [self.predicate evaluateWithObject:obj]) {
            return obj;
        }
    }
    return nil;
}
- (NSArray *)allObjects {
    NSMutableArray *res = [NSMutableArray new];
    id obj = nil;
    while ((obj = [self nextObject])) {
        [res addObject:obj];
    }
    return res;
}
@end

@implementation LSEnumerator
+ (instancetype)enumeratorForApplicationProxiesWithOptions:(NSUInteger)options {
    (void)options;
    MockEnumerator *e = [MockEnumerator new];
    e.items = [gEnumeratorApps copy];
    return (LSEnumerator *)e;
}
@end

@implementation LSApplicationWorkspace
+ (instancetype)defaultWorkspace {
    static LSApplicationWorkspace *ws;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ ws = [LSApplicationWorkspace new]; });
    return ws;
}
- (BOOL)uninstallApplication:(NSString *)appId withOptions:(NSDictionary *)options {
    (void)options;
    [gEventOrder addObject:[NSString stringWithFormat:@"ws_uninstall:%@", appId]];
    if (gWorkspaceUninstallResult) {
        MockAppProxy *p = gAppsById[appId];
        p.installed = NO;
        [gEnumeratorApps removeObject:p];
    }
    return gWorkspaceUninstallResult;
}
@end
#pragma clang diagnostic pop

bool registerPath(NSString *path, BOOL unregister, BOOL forceSystem) {
    (void)forceSystem;
    if (unregister) {
        [gEventOrder addObject:[NSString stringWithFormat:@"unregister:%@", path]];
        /* Verify bundle still exists on disk when unregister runs first. */
        BOOL exists = [[NSFileManager defaultManager] fileExistsAtPath:path];
        assert(exists);
        if (gRegisterPathUnregisterResult && gDropInstalledOnUnregister) {
            MockAppProxy *p = gAppsByPath[path];
            p.installed = NO;
            [gEnumeratorApps removeObject:p];
        }
    }
    return gRegisterPathUnregisterResult;
}

void cleanRestrictions(void) { gCleanRestrictionsCalls++; }
NSString *appIdForAppPath(NSString *appPath) { return gAppsByPath[appPath].bundleIdentifier; }
NSString *appPathForAppId(NSString *appId) { return gAppsById[appId].bundleURL.path; }
NSArray *trollStoreInstalledAppBundlePaths(void) { return @[]; }
"""

TESTS = r"""
static NSURL *makeDir(NSString *path) {
    NSError *err = nil;
    BOOL ok = [[NSFileManager defaultManager] createDirectoryAtPath:path withIntermediateDirectories:YES attributes:nil error:&err];
    assert(ok && err == nil);
    return [NSURL fileURLWithPath:path];
}

static void touchFile(NSString *path) {
    NSString *dir = [path stringByDeletingLastPathComponent];
    makeDir(dir);
    BOOL ok = [@"data" writeToFile:path atomically:YES encoding:NSUTF8StringEncoding error:nil];
    assert(ok);
}

static MockAppProxy *makeApp(NSString *root, NSString *bid, NSString *name,
                             NSDictionary *groups, NSArray *plugins, BOOL inEnum) {
    NSString *bundleCont = [root stringByAppendingPathComponent:[NSString stringWithFormat:@"Bundle/%@", name]];
    NSString *appPath = [bundleCont stringByAppendingPathComponent:[NSString stringWithFormat:@"%@.app", name]];
    touchFile([appPath stringByAppendingPathComponent:@"Info.plist"]);

    NSURL *dataURL = makeDir([root stringByAppendingPathComponent:[NSString stringWithFormat:@"Data/%@", name]]);
    touchFile([dataURL.path stringByAppendingPathComponent:@"prefs.plist"]);

    MockAppProxy *p = [MockAppProxy new];
    p.bundleIdentifier = bid;
    p.bundleURL = [NSURL fileURLWithPath:appPath];
    p.dataContainerURL = dataURL;
    p.groupContainerURLs = groups ?: @{};
    p.plugInKitPlugins = plugins ?: @[];
    p.installed = YES;

    gAppsById[bid] = p;
    gAppsByPath[appPath] = p;
    if (inEnum) [gEnumeratorApps addObject:p];
    return p;
}

int main(void) {
    @autoreleasepool {
        NSFileManager *fm = [NSFileManager defaultManager];
        NSString *tmp = [NSTemporaryDirectory() stringByAppendingPathComponent:[[NSUUID UUID] UUIDString]];
        makeDir(tmp);

        /* Case 1: Custom uninstall unregisters first, removes bundle, then removes data, plugin, and exclusive group; preserves shared/system groups. */
        gAppsById = [NSMutableDictionary new];
        gAppsByPath = [NSMutableDictionary new];
        gEnumeratorApps = [NSMutableArray new];
        gEventOrder = [NSMutableArray new];
        gWorkspaceUninstallResult = NO;
        gRegisterPathUnregisterResult = YES;
        gDropInstalledOnUnregister = YES;
        gCleanRestrictionsCalls = 0;
        gNotifications = [NSMutableArray new];

        NSURL *exclGrp = makeDir([tmp stringByAppendingPathComponent:@"Group/excl"]);
        NSURL *sharedAppGrp = makeDir([tmp stringByAppendingPathComponent:@"Group/sharedApp"]);
        NSURL *sharedPlugGrp = makeDir([tmp stringByAppendingPathComponent:@"Group/sharedPlug"]);
        NSURL *sysGrp = makeDir([tmp stringByAppendingPathComponent:@"SystemGroup/sys"]);
        NSURL *plugData = makeDir([tmp stringByAppendingPathComponent:@"PluginData/p1"]);

        MockPluginProxy *targetPlug = [MockPluginProxy new];
        targetPlug.pluginIdentifier = @"com.test.target.ext";
        targetPlug.dataContainerURL = plugData;
        targetPlug.groupContainerURLs = @{@"group.shared.plug": sharedPlugGrp};

        MockAppProxy *target = makeApp(tmp, @"com.test.target", @"Target",
            @{@"group.excl": exclGrp, @"group.shared.app": sharedAppGrp, @"systemgroup.com.apple.test": sysGrp},
            @[targetPlug], NO /* intentionally omitted from enumerator to test count==1 bug */);

        /* Another app owning group.shared.app */
        makeApp(tmp, @"com.test.other1", @"Other1", @{@"group.shared.app": sharedAppGrp}, @[], YES);

        /* Another app whose plugin owns group.shared.plug */
        MockPluginProxy *otherPlug = [MockPluginProxy new];
        otherPlug.pluginIdentifier = @"com.test.other2.ext";
        otherPlug.groupContainerURLs = @{@"group.shared.plug": sharedPlugGrp};
        makeApp(tmp, @"com.test.other2", @"Other2", @{}, @[otherPlug], YES);

        int rc = uninstallApp(target.bundleURL.path, @"com.test.target", YES);
        assert(rc == 0);
        assert(gCleanRestrictionsCalls == 1);
        assert(![fm fileExistsAtPath:[target.bundleURL.path stringByDeletingLastPathComponent]]);
        assert(![fm fileExistsAtPath:target.dataContainerURL.path]);
        assert(![fm fileExistsAtPath:plugData.path]);
        assert(![fm fileExistsAtPath:exclGrp.path]);
        /* Shared and system groups MUST still exist even though target wasn't in enumerator! */
        assert([fm fileExistsAtPath:sharedAppGrp.path]);
        assert([fm fileExistsAtPath:sharedPlugGrp.path]);
        assert([fm fileExistsAtPath:sysGrp.path]);
        assert([gEventOrder[0] hasPrefix:@"unregister:"]);

        /* Case 2: Unregister failure while still installed MUST NOT delete bundle or any container. */
        gRegisterPathUnregisterResult = NO;
        NSURL *keepGrp = makeDir([tmp stringByAppendingPathComponent:@"Group/keep"]);
        MockAppProxy *failApp = makeApp(tmp, @"com.test.fail", @"FailApp", @{@"group.keep": keepGrp}, @[], YES);
        rc = uninstallApp(failApp.bundleURL.path, @"com.test.fail", YES);
        assert(rc == 1);
        assert([fm fileExistsAtPath:failApp.bundleURL.path]);
        assert([fm fileExistsAtPath:failApp.dataContainerURL.path]);
        assert([fm fileExistsAtPath:keepGrp.path]);

        /* Case 3: Missing container (ENOENT) still succeeds cleanly; non-ENOENT removal failure propagates rc == 1. */
        gRegisterPathUnregisterResult = YES;
        MockAppProxy *missingDataApp = makeApp(tmp, @"com.test.missing", @"Missing", @{}, @[], YES);
        [fm removeItemAtURL:missingDataApp.dataContainerURL error:nil];
        assert(uninstallApp(missingDataApp.bundleURL.path, @"com.test.missing", YES) == 0);

        NSString *lockedParent = [tmp stringByAppendingPathComponent:@"LockedData"];
        NSURL *lockedChild = makeDir([lockedParent stringByAppendingPathComponent:@"child"]);
        MockAppProxy *permApp = makeApp(tmp, @"com.test.perm", @"Perm", @{}, @[], YES);
        permApp.dataContainerURL = lockedChild;
        assert(chmod(lockedParent.fileSystemRepresentation, 0555) == 0);
        int permRc = uninstallApp(permApp.bundleURL.path, @"com.test.perm", YES);
        assert(chmod(lockedParent.fileSystemRepresentation, 0755) == 0);
        if (geteuid() != 0) {
            assert(permRc == 1);
        }

        /* Case 4: System method returning NO falls back to registerPath(..., YES, YES) and cleans up bundle & containers. */
        gWorkspaceUninstallResult = NO;
        gRegisterPathUnregisterResult = YES;
        [gEventOrder removeAllObjects];
        NSURL *fbGrp = makeDir([tmp stringByAppendingPathComponent:@"Group/fallback"]);
        MockAppProxy *fbApp = makeApp(tmp, @"com.test.fallback", @"Fallback", @{@"group.fallback": fbGrp}, @[], YES);
        assert(uninstallApp(fbApp.bundleURL.path, @"com.test.fallback", NO) == 0);
        assert(gEventOrder.count == 2);
        assert([gEventOrder[0] isEqualToString:@"ws_uninstall:com.test.fallback"]);
        assert([gEventOrder[1] hasPrefix:@"unregister:"]);
        assert(![fm fileExistsAtPath:[fbApp.bundleURL.path stringByDeletingLastPathComponent]]);
        assert(![fm fileExistsAtPath:fbApp.dataContainerURL.path]);
        assert(![fm fileExistsAtPath:fbGrp.path]);

        [fm removeItemAtPath:tmp error:nil];
    }
    printf("TrollStore uninstall safety & shared-group ownership ASan+UBSan checks passed\n");
    return 0;
}
"""


def main():
    import plistlib
    with (ROOT / "RootHelper/entitlements.plist").open("rb") as f:
        ent = plistlib.load(f)
    assert ent.get("com.apple.private.coreservices.can-register-install-results") is True
    assert ent.get("com.apple.private.coreservices.canmaplsdatabase") is True
    assert "InstallForLaunchServices" in ent.get("com.apple.private.mobileinstall.allowedSPI", [])

    uninstall_src = (ROOT / "RootHelper/uninstall.m").read_text()
    # Strip the production header imports at the top of uninstall.m; test harness supplies stubs for CoreServices/uicache/TSUtil.
    marker = "extern void cleanRestrictions(void);"
    body = uninstall_src[uninstall_src.index(marker) + len(marker):]
    body = body.replace("extern NSString *appPathForAppId(NSString *appId);", "")

    with tempfile.TemporaryDirectory() as tmp:
        mfile = Path(tmp) / "test_uninstall.m"
        prog = Path(tmp) / "test_uninstall"
        mfile.write_text(MOCK_PREFIX + "\n" + body + "\n" + TESTS)
        subprocess.run([
            "clang",
            "-fobjc-arc",
            "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer",
            "-Wall", "-Wextra", "-Werror",
            "-Wno-unused-function",
            "-I", str(ROOT / "Shared"),
            str(mfile),
            "-framework", "Foundation",
            "-o", str(prog),
        ], check=True)
        subprocess.run([str(prog)], check=True)


if __name__ == "__main__":
    main()
