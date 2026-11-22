Add-Type -AssemblyName PresentationFramework
$contextType = [System.Windows.Controls.Button].Assembly.GetType('System.Windows.Baml2006.WpfSharedBamlSchemaContext')
$context = [Activator]::CreateInstance($contextType, $true)
$method = $contextType.GetMethod('CreateKnownMember', [System.Reflection.BindingFlags]'Instance,NonPublic', $null, [type[]]@([int16]), $null)
foreach ($id in 105, 109, 110, 14, 24, 25, 26, 35) {
    $member = $method.Invoke($context, @([int16]$id))
    [pscustomobject]@{ Id = $id; Member = $member.ToString() }
}
$typeMethod = $contextType.GetMethod('GetKnownBamlType', [System.Reflection.BindingFlags]'Instance,NonPublic', $null, [type[]]@([int16]), $null)
foreach ($id in 81, 578, 638) {
    $knownType = $typeMethod.Invoke($context, @([int16](-$id)))
    [pscustomobject]@{ Id = $id; Type = $knownType.ToString() }
}
$recordType = [System.Windows.Controls.Button].Assembly.GetType('System.Windows.Baml2006.Baml2006RecordType')
foreach ($id in 38, 55, 56) {
    [pscustomobject]@{ Id = $id; Record = [Enum]::GetName($recordType, $id) }
}
