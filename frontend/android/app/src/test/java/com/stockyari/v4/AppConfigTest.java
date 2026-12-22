package com.stockyari.v4;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;

import java.io.File;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;
import javax.xml.parsers.DocumentBuilderFactory;
import org.junit.Test;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.NodeList;

/** Security and naming settings that a build would otherwise change silently. Runs without a device. */
public class AppConfigTest {

    private static Document xml(String path) throws Exception {
        return DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(new File("src/main", path));
    }

    private static Element first(Document document, String tag) {
        return (Element) document.getElementsByTagName(tag).item(0);
    }

    @Test
    public void appDataIsNotBackedUpAndTrafficIsEncrypted() throws Exception {
        Element application = first(xml("AndroidManifest.xml"), "application");
        assertEquals("false", application.getAttribute("android:allowBackup"));
        assertEquals("false", application.getAttribute("android:usesCleartextTraffic"));
        Element base = first(xml("res/xml/network_security_config.xml"), "base-config");
        assertEquals("false", base.getAttribute("cleartextTrafficPermitted"));
    }

    @Test
    public void unencryptedTrafficIsLimitedToTheDeveloperMachine() throws Exception {
        NodeList domains = xml("res/xml/network_security_config.xml").getElementsByTagName("domain");
        Set<String> hosts = new HashSet<>();
        for (int i = 0; i < domains.getLength(); i++) hosts.add(domains.item(i).getTextContent().trim());
        assertEquals(new HashSet<>(Arrays.asList("localhost", "127.0.0.1", "10.0.2.2")), hosts);
    }

    @Test
    public void onlyNetworkPermissionsAreRequested() throws Exception {
        NodeList requested = xml("AndroidManifest.xml").getElementsByTagName("uses-permission");
        Set<String> names = new HashSet<>();
        for (int i = 0; i < requested.getLength(); i++) names.add(((Element) requested.item(i)).getAttribute("android:name"));
        assertEquals(
            new HashSet<>(Arrays.asList("android.permission.INTERNET", "android.permission.ACCESS_NETWORK_STATE")), names);
    }

    @Test
    public void everyVisibleNameSaysV5() throws Exception {
        NodeList strings = xml("res/values/strings.xml").getElementsByTagName("string");
        for (int i = 0; i < strings.getLength(); i++) {
            Element string = (Element) strings.item(i);
            assertFalse(string.getTextContent(), string.getTextContent().contains("V4"));
            if (string.getAttribute("name").equals("app_name")) assertEquals("StockYari V5", string.getTextContent());
        }
    }
}
