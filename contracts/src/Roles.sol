// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title Roles
/// @notice Phân quyền tối giản dùng chung cho 3 hợp đồng: một owner và danh sách ví được phép ghi.
///         Người triển khai là owner và được cấp quyền ghi ngay khi tạo hợp đồng.
///         (Đủ cho demo; bản đa doanh nghiệp có thể thay bằng OpenZeppelin AccessControl.)
abstract contract Roles {
    address public owner;
    mapping(address => bool) public isWriter;

    event OwnershipTransferred(address indexed previousOwner, address indexed newOwner);
    event WriterSet(address indexed account, bool allowed);

    error NotOwner();
    error NotWriter();

    constructor() {
        owner = msg.sender;
        isWriter[msg.sender] = true;
        emit OwnershipTransferred(address(0), msg.sender);
        emit WriterSet(msg.sender, true);
    }

    modifier onlyOwner() {
        if (msg.sender != owner) revert NotOwner();
        _;
    }

    modifier onlyWriter() {
        if (!isWriter[msg.sender]) revert NotWriter();
        _;
    }

    function setWriter(address account, bool allowed) external onlyOwner {
        isWriter[account] = allowed;
        emit WriterSet(account, allowed);
    }

    function transferOwnership(address newOwner) external onlyOwner {
        require(newOwner != address(0), "Roles: zero owner");
        emit OwnershipTransferred(owner, newOwner);
        owner = newOwner;
    }
}
