// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {AnchorRegistry} from "../src/AnchorRegistry.sol";
import {DeviceRegistry} from "../src/DeviceRegistry.sol";
import {RecallRegistry} from "../src/RecallRegistry.sol";

interface Vm {
    function addr(uint256 privateKey) external returns (address);
    function sign(uint256 privateKey, bytes32 digest) external returns (uint8 v, bytes32 r, bytes32 s);
}

/// Ví lạ: gọi hợp đồng từ một địa chỉ không được cấp quyền.
contract Stranger {
    function tryAnchor(AnchorRegistry r, bytes32 root) external returns (bool ok) {
        try r.anchor(root, 1) { ok = true; } catch { ok = false; }
    }
    function tryRegister(DeviceRegistry r, bytes32 id) external returns (bool ok) {
        try r.registerDevice(id, keccak256("pk"), "fake") { ok = true; } catch { ok = false; }
    }
    function tryRecall(RecallRegistry r) external returns (bool ok) {
        try r.publishRecall(keccak256("LOT"), 1, "x", "y") { ok = true; } catch { ok = false; }
    }
    function relayAnchor(AnchorRegistry r, bytes32 root, uint32 count, bytes calldata sig)
        external
        returns (bool ok, uint256 id)
    {
        try r.anchorWithSig(root, count, sig) returns (uint256 value) { return (true, value); }
        catch { return (false, 0); }
    }
}

/// Test không phụ thuộc forge-std: hàm test_* revert = fail.
contract RegistriesTest {
    AnchorRegistry anchorReg;
    DeviceRegistry deviceReg;
    RecallRegistry recallReg;
    Stranger stranger;

    address constant VM_ADDRESS = address(uint160(uint256(keccak256("hevm cheat code"))));

    function setUp() public {
        anchorReg = new AnchorRegistry();
        deviceReg = new DeviceRegistry();
        recallReg = new RecallRegistry();
        stranger = new Stranger();
    }

    function test_OldRootStillVerifiableAfterNewBatch() public {
        bytes32 r1 = keccak256("batch-1");
        bytes32 r2 = keccak256("batch-2");
        anchorReg.anchor(r1, 9);
        anchorReg.anchor(r2, 3);
        require(anchorReg.latestRoot() == r2, "latest");
        require(anchorReg.anchoredAt(r1) > 0, "old root must stay verifiable");
        require(anchorReg.anchoredAt(r2) > 0, "new root");
        require(anchorReg.anchoredAt(keccak256("never")) == 0, "unknown root");
        require(anchorReg.count() == 2, "count");
    }

    function test_RejectDuplicateRoot() public {
        bytes32 r = keccak256("dup");
        anchorReg.anchor(r, 1);
        try anchorReg.anchor(r, 1) { revert("duplicate accepted"); } catch {}
    }

    function test_StrangerCannotWrite() public {
        require(!stranger.tryAnchor(anchorReg, keccak256("fake-root")), "stranger anchored");
        require(!stranger.tryRegister(deviceReg, keccak256("fake-printer-99")), "stranger registered device");
        require(!stranger.tryRecall(recallReg), "stranger published recall");
    }

    function test_GrantedWriterCanWrite() public {
        anchorReg.setWriter(address(stranger), true);
        require(stranger.tryAnchor(anchorReg, keccak256("granted")), "granted writer blocked");
        anchorReg.setWriter(address(stranger), false);
        require(!stranger.tryAnchor(anchorReg, keccak256("revoked")), "revoked writer still writes");
    }

    function test_DeviceRegisterAndRevoke() public {
        bytes32 id = keccak256("printer-01");
        deviceReg.registerDevice(id, keccak256("pk1"), "may in");
        require(deviceReg.isActive(id), "active");
        deviceReg.revokeDevice(id);
        require(!deviceReg.isActive(id), "revoked");
    }

    function test_AnchorWithSigOnlyAuthorizedSigner() public {
        uint256 factoryPk = 0xA11CE;
        address factory = Vm(VM_ADDRESS).addr(factoryPk);
        bytes32 root = keccak256("root-eip712");
        bytes32 digest = anchorReg.anchorDigest(root, 7);
        (uint8 v, bytes32 r, bytes32 s) = Vm(VM_ADDRESS).sign(factoryPk, digest);
        bytes memory sig = abi.encodePacked(r, s, v);
        // Ví chưa được cấp quyền -> từ chối, dù relayer là người lạ.
        (bool ok,) = stranger.relayAnchor(anchorReg, root, 7, sig);
        require(!ok, "unauthorized signer accepted");
        anchorReg.setWriter(factory, true);
        // Chữ ký sai eventCount -> từ chối.
        (bool okWrong,) = stranger.relayAnchor(anchorReg, root, 8, sig);
        require(!okWrong, "wrong payload accepted");
        // Relayer người lạ gửi hộ chữ ký đúng của ví nhà máy -> chấp nhận, submitter là ví ký.
        (bool ok2, uint256 id) = stranger.relayAnchor(anchorReg, root, 7, sig);
        require(ok2, "relayed signature rejected");
        require(anchorReg.anchoredAt(root) > 0, "root not anchored");
        (bytes32 anchoredRoot, address submitter, , uint32 count) = anchorReg.getAnchor(id);
        require(anchoredRoot == root && submitter == factory && count == 7, "anchor fields");
        // Chữ ký không được dùng lại cho root khác.
        (bool okReplay,) = stranger.relayAnchor(anchorReg, keccak256("other"), 7, sig);
        require(!okReplay, "signature replayed");
    }

    function test_RecallLevelBounds() public {
        recallReg.publishRecall(keccak256("LOT2611B"), 2, "tap chat", "QD-01");
        require(recallReg.count() == 1, "count");
        try recallReg.publishRecall(keccak256("LOT"), 4, "x", "y") { revert("level 4 accepted"); } catch {}
    }
}
