// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Roles} from "./Roles.sol";

/// @title DeviceRegistry
/// @notice Danh bạ khoá công khai của thiết bị (máy in, camera, trạm đóng thùng, cảm biến).
///         Khoá công khai chỉ được đăng ký/thu hồi qua chain bởi ví được cấp quyền (isWriter),
///         nên người lạ không thể tự đăng ký thiết bị giả và máy chủ không thể âm thầm thêm khoá.
contract DeviceRegistry is Roles {
    struct Device {
        bytes32 pubKeyHash;
        address owner;
        bool active;
        uint64 registeredAt;
        uint64 revokedAt;
        string metadata;
    }

    mapping(bytes32 => Device) private _devices;
    bytes32[] private _ids;

    event DeviceRegistered(bytes32 indexed deviceId, bytes32 indexed pubKeyHash, address indexed owner, string metadata);
    event DeviceRevoked(bytes32 indexed deviceId, address indexed by);

    function registerDevice(bytes32 deviceId, bytes32 pubKeyHash, string calldata metadata)
        external
        onlyWriter
    {
        require(deviceId != bytes32(0), "DeviceRegistry: empty id");
        require(pubKeyHash != bytes32(0), "DeviceRegistry: empty pubkey");
        Device storage d = _devices[deviceId];
        require(d.owner == address(0), "DeviceRegistry: already registered");
        d.pubKeyHash = pubKeyHash;
        d.owner = msg.sender;
        d.active = true;
        d.registeredAt = uint64(block.timestamp);
        d.metadata = metadata;
        _ids.push(deviceId);
        emit DeviceRegistered(deviceId, pubKeyHash, msg.sender, metadata);
    }

    function revokeDevice(bytes32 deviceId) external {
        Device storage d = _devices[deviceId];
        require(d.owner == msg.sender || isWriter[msg.sender], "DeviceRegistry: not allowed");
        require(d.active, "DeviceRegistry: inactive");
        d.active = false;
        d.revokedAt = uint64(block.timestamp);
        emit DeviceRevoked(deviceId, msg.sender);
    }

    function isActive(bytes32 deviceId) external view returns (bool) {
        return _devices[deviceId].active;
    }

    function getDevice(bytes32 deviceId)
        external
        view
        returns (bytes32 pubKeyHash, address owner, bool active, uint64 registeredAt, uint64 revokedAt, string memory metadata)
    {
        Device storage d = _devices[deviceId];
        return (d.pubKeyHash, d.owner, d.active, d.registeredAt, d.revokedAt, d.metadata);
    }

    function deviceCount() external view returns (uint256) {
        return _ids.length;
    }
}
